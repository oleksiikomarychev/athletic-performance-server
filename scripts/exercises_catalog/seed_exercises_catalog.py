"""Step 6.4: Idempotent async seeder for exercise_list, local media storage, sequence sync, and Redis invalidation."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .taxonomy import (
    DEFAULT_ATTRIBUTION,
    DEFAULT_CALENDAR_PLANS_PATH,
    DEFAULT_MUSCLE_METADATA_PATH,
    REPO_ROOT,
    build_search_text,
    extract_calendar_plan_exercise_ids,
    load_core_snapshot,
    load_muscle_keys,
    load_valid_muscle_groups,
    resolve_dataset_media_relpaths,
)
from .validate_catalog_artifact import validate_catalog_artifact

_EXERCISES_SERVICE_DIR = REPO_ROOT / "services" / "exercises-service"
if str(_EXERCISES_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_EXERCISES_SERVICE_DIR))

from exercises_service.models import ExerciseList  # noqa: E402
from exercises_service.services.media_storage import (  # noqa: E402
    IMAGE_MEDIA_TYPES,
    LocalFileMediaStorage,
    MediaStorage,
    S3MediaStorage,
)

logger = logging.getLogger(__name__)

# Fields allowed to be written onto existing core exercises (canonical fields are NEVER overwritten)
CORE_ENRICHMENT_FIELDS: tuple[str, ...] = (
    "external_source",
    "external_id",
    "media_id",
    "attribution",
    "equipment_detail",
    "catalog_tier",
    "name_i18n",
    "aliases",
    "instructions",
    "instruction_steps",
    "search_text",
)

POSTGRES_SYNC_SEQUENCE_SQL = (
    "SELECT setval(pg_get_serial_sequence('exercise_list', 'id'), COALESCE((SELECT MAX(id) FROM exercise_list), 1))"
)


@dataclass
class SeedReport:
    """Summary counters and diagnostics produced by a catalog seed run."""

    dry_run: bool = False
    core_updated: int = 0
    core_missing_in_db: list[int] = field(default_factory=list)
    extended_inserted: int = 0
    extended_updated: int = 0
    extended_skipped_duplicates: list[str] = field(default_factory=list)
    images_copied: int = 0
    gifs_copied: int = 0
    media_preserved: int = 0
    media_missing: list[str] = field(default_factory=list)
    sequence_synced: bool = False
    redis_invalidated: bool = False
    affected_ids: list[int] = field(default_factory=list)


def _image_url_for(exercise_id: int) -> str:
    return f"/exercises/definitions/{exercise_id}/media/image"


def _gif_url_for(exercise_id: int) -> str:
    return f"/exercises/definitions/{exercise_id}/media/gif"


def _find_dataset_file(dataset_root: Path | None, relpath: str | None) -> Path | None:
    if dataset_root is None or not relpath:
        return None
    for candidate in (dataset_root / relpath, dataset_root / "data" / relpath):
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def _sync_exercise_media(
    db_row: ExerciseList,
    record: dict[str, Any],
    *,
    storage: MediaStorage | None,
    dataset_root: Path | None,
    is_core: bool,
    overwrite_media: bool,
    dry_run: bool,
    report: SeedReport,
) -> None:
    """Copy .jpg and .gif atomically via MediaStorage BEFORE publishing image_url/gif_url."""
    if storage is None or dataset_root is None:
        return
    if not record.get("external_id"):
        return

    ex_id = int(db_row.id)
    image_rel, gif_rel = resolve_dataset_media_relpaths(record)

    # 1. Preview image
    existing_image_disk = storage.get_image(ex_id)
    has_existing_image = bool(db_row.image_url) or (existing_image_disk is not None)
    should_preserve_image = not overwrite_media and (
        (is_core and has_existing_image) or (not is_core and bool(db_row.image_url) and existing_image_disk is not None)
    )
    if should_preserve_image:
        if not dry_run and existing_image_disk is not None and not db_row.image_url:
            db_row.image_url = _image_url_for(ex_id)
        report.media_preserved += 1
    else:
        src_img = _find_dataset_file(dataset_root, image_rel)
        if src_img is None:
            report.media_missing.append(f"id={ex_id} image={image_rel}")
        else:
            ext = src_img.suffix.lstrip(".").lower()
            if ext not in IMAGE_MEDIA_TYPES:
                report.media_missing.append(f"id={ex_id} unsupported_image_ext={src_img.name}")
            else:
                if not dry_run:
                    data = src_img.read_bytes()
                    storage.save_image(ex_id, data, ext)
                    db_row.image_url = _image_url_for(ex_id)
                report.images_copied += 1

    # 2. GIF animation
    existing_gif_disk = storage.get_gif(ex_id)
    has_existing_gif = bool(db_row.gif_url) or (existing_gif_disk is not None)
    should_preserve_gif = not overwrite_media and (
        (is_core and has_existing_gif) or (not is_core and bool(db_row.gif_url) and existing_gif_disk is not None)
    )
    if should_preserve_gif:
        if not dry_run and existing_gif_disk is not None and not db_row.gif_url:
            db_row.gif_url = _gif_url_for(ex_id)
        report.media_preserved += 1
    else:
        src_gif = _find_dataset_file(dataset_root, gif_rel)
        if src_gif is None:
            report.media_missing.append(f"id={ex_id} gif={gif_rel}")
        else:
            if not dry_run:
                data = src_gif.read_bytes()
                storage.save_gif(ex_id, data)
                db_row.gif_url = _gif_url_for(ex_id)
            report.gifs_copied += 1


def _get_session_dialect_name(session: AsyncSession) -> str:
    bind = session.get_bind()
    if bind is not None and getattr(bind, "dialect", None) is not None:
        return str(bind.dialect.name)
    return ""


async def invalidate_redis_cache(
    affected_ids: Iterable[int],
    *,
    redis_host: str | None = None,
    redis_port: int | None = None,
    redis_db: int | None = None,
    redis_password: str | None = None,
) -> bool:
    """Invalidate exercises-service Redis catalog cache; returns False with warning if offline."""
    host = redis_host or os.getenv("EXERCISES_REDIS_HOST")
    if not host:
        return False

    port = redis_port if redis_port is not None else int(os.getenv("EXERCISES_REDIS_PORT", "6379"))
    db = redis_db if redis_db is not None else int(os.getenv("EXERCISES_REDIS_DB", "0"))
    password = redis_password if redis_password is not None else os.getenv("EXERCISES_REDIS_PASSWORD")

    try:
        import redis.asyncio as aioredis

        from exercises_service.redis_client import RedisClient

        pool = aioredis.ConnectionPool(
            host=host,
            port=port,
            db=db,
            password=password,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        raw_redis = aioredis.Redis(connection_pool=pool)
        await raw_redis.ping()

        wrapper = RedisClient()
        wrapper._client = raw_redis
        wrapper._initialized = True
        try:
            await wrapper.invalidate_exercise_cache(
                definition_ids=list(affected_ids),
                invalidate_lists=True,
            )
            return True
        finally:
            await wrapper.close()
    except Exception as exc:
        logger.warning("Redis cache invalidation skipped (unreachable or failed): %s", exc)
        return False


async def seed_catalog_session(
    session: AsyncSession,
    artifact: dict[str, Any],
    *,
    media_storage: MediaStorage | None = None,
    dataset_root: Path | None = None,
    dry_run: bool = False,
    overwrite_media: bool = False,
) -> SeedReport:
    """Seed core enrichments and extended exercises into an open AsyncSession."""
    report = SeedReport(dry_run=dry_run)
    affected_ids: list[int] = []

    # 1. Backfill enrichment fields onto existing core records (NEVER overwriting canonical fields)
    core_items: list[dict[str, Any]] = list(artifact.get("core_enrichments") or [])
    existing_core_ids: set[int] = set()

    for item in core_items:
        cid = int(item["id"])
        db_row = await session.get(ExerciseList, cid)
        if db_row is None:
            report.core_missing_in_db.append(cid)
            continue

        existing_core_ids.add(cid)
        enrichment_values: dict[str, Any] = {
            "external_source": item.get("external_source"),
            "external_id": item.get("external_id"),
            "media_id": item.get("media_id"),
            "attribution": item.get("attribution"),
            "equipment_detail": item.get("equipment_detail"),
            "catalog_tier": "core",
            "name_i18n": item.get("name_i18n"),
            "aliases": item.get("aliases"),
            "instructions": item.get("instructions"),
            "instruction_steps": item.get("instruction_steps"),
        }
        enrichment_values["search_text"] = build_search_text(
            db_row.name,
            enrichment_values["name_i18n"],
            enrichment_values["aliases"],
            enrichment_values["equipment_detail"],
        )

        for field_name in CORE_ENRICHMENT_FIELDS:
            if not dry_run:
                setattr(db_row, field_name, enrichment_values[field_name])

        _sync_exercise_media(
            db_row,
            item,
            storage=media_storage,
            dataset_root=dataset_root,
            is_core=True,
            overwrite_media=overwrite_media,
            dry_run=dry_run,
            report=report,
        )
        report.core_updated += 1
        affected_ids.append(cid)

    # Also track all existing DB names so Postgres unique index ix_exercise_list_name is never violated
    all_existing_rows_result = await session.execute(select(ExerciseList.id, ExerciseList.name))
    all_existing_rows = all_existing_rows_result.all()
    valid_db_ids = {int(row[0]) for row in all_existing_rows} | existing_core_ids
    existing_names_to_id: dict[str, int] = {str(row[1]).strip().lower(): int(row[0]) for row in all_existing_rows}

    # 2. Idempotent upsert of extended records keyed by (external_source, external_id)
    existing_ext_result = await session.execute(
        select(ExerciseList).where(
            ExerciseList.external_source.is_not(None),
            ExerciseList.external_id.is_not(None),
        )
    )
    existing_by_ext_key: dict[tuple[str, str], ExerciseList] = {
        (str(row.external_source), str(row.external_id)): row for row in existing_ext_result.scalars().all()
    }

    for item in artifact.get("extended_exercises") or []:
        ext_source = str(item["external_source"])
        ext_id = str(item["external_id"])
        ext_key = (ext_source, ext_id)
        norm_name = str(item["name"]).strip().lower()

        raw_root = item.get("root_exercise_id")
        resolved_root = int(raw_root) if raw_root is not None and int(raw_root) in valid_db_ids else None

        search_text = build_search_text(
            item["name"],
            item.get("name_i18n"),
            item.get("aliases"),
            item.get("equipment_detail"),
        )

        db_row = existing_by_ext_key.get(ext_key)
        if db_row is None and norm_name in existing_names_to_id:
            # Guard against Postgres UNIQUE ix_exercise_list_name collision with core or earlier extended row
            owner_id = existing_names_to_id[norm_name]
            logger.warning(
                "Skipping extended external_id=%s (%r): name already exists on id=%s",
                ext_id,
                item["name"],
                owner_id,
            )
            report.extended_skipped_duplicates.append(f"ext={ext_id} name={item['name']} owner_id={owner_id}")
            continue
        if db_row is not None:
            if not dry_run:
                db_row.name = item["name"]
                db_row.muscle_group = item["muscle_group"]
                db_row.equipment = item["equipment"]
                db_row.equipment_detail = item.get("equipment_detail")
                db_row.target_muscles = list(item.get("target_muscles") or [])
                db_row.synergist_muscles = list(item.get("synergist_muscles") or [])
                db_row.movement_type = item.get("movement_type")
                db_row.region = item.get("region")
                db_row.root_exercise_id = resolved_root
                db_row.media_id = item.get("media_id")
                db_row.attribution = item.get("attribution") or DEFAULT_ATTRIBUTION
                db_row.catalog_tier = "extended"
                db_row.name_i18n = item.get("name_i18n")
                db_row.aliases = item.get("aliases")
                db_row.instructions = item.get("instructions")
                db_row.instruction_steps = item.get("instruction_steps")
                db_row.search_text = search_text

            _sync_exercise_media(
                db_row,
                item,
                storage=media_storage,
                dataset_root=dataset_root,
                is_core=False,
                overwrite_media=overwrite_media,
                dry_run=dry_run,
                report=report,
            )
            report.extended_updated += 1
            affected_ids.append(int(db_row.id))
        else:
            new_row = ExerciseList(
                name=item["name"],
                muscle_group=item["muscle_group"],
                equipment=item["equipment"],
                equipment_detail=item.get("equipment_detail"),
                target_muscles=list(item.get("target_muscles") or []),
                synergist_muscles=list(item.get("synergist_muscles") or []),
                movement_type=item.get("movement_type"),
                region=item.get("region"),
                root_exercise_id=resolved_root,
                external_source=ext_source,
                external_id=ext_id,
                media_id=item.get("media_id"),
                attribution=item.get("attribution") or DEFAULT_ATTRIBUTION,
                catalog_tier="extended",
                name_i18n=item.get("name_i18n"),
                aliases=item.get("aliases"),
                instructions=item.get("instructions"),
                instruction_steps=item.get("instruction_steps"),
                search_text=search_text,
            )
            if not dry_run:
                session.add(new_row)
                await session.flush()
                existing_by_ext_key[ext_key] = new_row
                existing_names_to_id[norm_name] = int(new_row.id)
                valid_db_ids.add(int(new_row.id))
                _sync_exercise_media(
                    new_row,
                    item,
                    storage=media_storage,
                    dataset_root=dataset_root,
                    is_core=False,
                    overwrite_media=overwrite_media,
                    dry_run=dry_run,
                    report=report,
                )
                affected_ids.append(int(new_row.id))
            else:
                existing_names_to_id[norm_name] = -1
            report.extended_inserted += 1

    # 3. Synchronize PostgreSQL serial sequence
    dialect_name = _get_session_dialect_name(session)
    if dialect_name == "postgresql" and not dry_run:
        await session.execute(text(POSTGRES_SYNC_SEQUENCE_SQL))
        report.sequence_synced = True

    if dry_run:
        await session.rollback()
    else:
        await session.commit()

    report.affected_ids = affected_ids
    return report


async def seed_exercises_catalog(
    artifact: dict[str, Any],
    *,
    db_url: str | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    media_dir: Path | str | None = None,
    media_backend: str = "local",
    s3_endpoint: str | None = None,
    s3_bucket: str | None = None,
    s3_prefix: str = "exercises",
    s3_access_key: str | None = None,
    s3_secret_key: str | None = None,
    dataset_root: Path | None = None,
    dry_run: bool = False,
    overwrite_media: bool = False,
    skip_validation: bool = False,
    core_snapshot_path: Path | None = None,
    calendar_plans_path: Path = DEFAULT_CALENDAR_PLANS_PATH,
    muscle_metadata_path: Path = DEFAULT_MUSCLE_METADATA_PATH,
    redis_host: str | None = None,
    redis_port: int | None = None,
    redis_db: int | None = None,
    redis_password: str | None = None,
) -> SeedReport:
    """Validate artifact, run idempotent DB + media seed, and invalidate Redis cache."""
    if not skip_validation:
        core_snapshot = load_core_snapshot(core_snapshot_path)
        calendar_plan_ids = extract_calendar_plan_exercise_ids(calendar_plans_path)
        valid_muscle_keys = load_muscle_keys(muscle_metadata_path)
        valid_muscle_groups = load_valid_muscle_groups(muscle_metadata_path)
        validation = validate_catalog_artifact(
            artifact,
            core_snapshot=core_snapshot,
            calendar_plan_ids=calendar_plan_ids,
            valid_muscle_keys=valid_muscle_keys,
            valid_muscle_groups=valid_muscle_groups,
            dataset_root=dataset_root,
            skip_media_files=(dataset_root is None),
        )
        if not validation.ok:
            joined = "\n  - ".join(validation.errors)
            raise ValueError(f"Catalog artifact failed zero-trust validation:\n  - {joined}")

    resolved_backend = (media_backend or os.getenv("EXERCISES_MEDIA_BACKEND") or "local").strip().lower()
    if resolved_backend in {"s3", "rustfs"}:
        s3_storage = S3MediaStorage(
            endpoint=s3_endpoint or os.getenv("MEDIA_S3_ENDPOINT", "http://127.0.0.1:9090"),
            bucket=s3_bucket or os.getenv("MEDIA_S3_BUCKET", "workout-media"),
            access_key=s3_access_key or os.getenv("RUSTFS_ACCESS_KEY", "rustfsadmin"),
            secret_key=s3_secret_key or os.getenv("RUSTFS_SECRET_KEY", "rustfsadminpassword"),
            prefix=s3_prefix or os.getenv("MEDIA_S3_PREFIX", "exercises"),
        )
        if not dry_run:
            s3_storage.ensure_bucket()
        media_storage: MediaStorage | None = s3_storage
    else:
        media_storage = LocalFileMediaStorage(media_dir) if media_dir is not None else None

    engine = None
    if session_factory is None:
        resolved_url = db_url or os.getenv("EXERCISES_DATABASE_URL") or os.getenv("DATABASE_URL")
        if not resolved_url:
            raise ValueError("Database URL must be provided via --db-url or EXERCISES_DATABASE_URL")
        engine = create_async_engine(resolved_url, future=True)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with session_factory() as session:
            report = await seed_catalog_session(
                session,
                artifact,
                media_storage=media_storage,
                dataset_root=dataset_root,
                dry_run=dry_run,
                overwrite_media=overwrite_media,
            )
    finally:
        if engine is not None:
            await engine.dispose()

    if not dry_run:
        report.redis_invalidated = await invalidate_redis_cache(
            report.affected_ids,
            redis_host=redis_host,
            redis_port=redis_port,
            redis_db=redis_db,
            redis_password=redis_password,
        )

    return report


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Idempotent async seeder for exercise_list, local media storage, and Redis cache invalidation."
    )
    parser.add_argument("--artifact", type=Path, required=True, help="Path to validated catalog artifact JSON")
    parser.add_argument(
        "--db-url",
        type=str,
        default=None,
        help="Async SQLAlchemy database URL (defaults to EXERCISES_DATABASE_URL / DATABASE_URL)",
    )
    parser.add_argument(
        "--media-dir",
        type=Path,
        default=Path(os.getenv("EXERCISES_MEDIA_DIR", "/app/data/exercise_media")),
        help="Target EXERCISES_MEDIA_DIR directory for {id}/{image.jpg,animation.gif}",
    )
    parser.add_argument(
        "--media-backend",
        choices=("local", "s3", "rustfs"),
        default=os.getenv("EXERCISES_MEDIA_BACKEND", "local"),
        help="Media storage backend for seeding: local filesystem or S3/RustFS",
    )
    parser.add_argument("--s3-endpoint", type=str, default=None, help="S3/RustFS endpoint URL")
    parser.add_argument("--s3-bucket", type=str, default=None, help="S3/RustFS bucket name")
    parser.add_argument("--s3-prefix", type=str, default="exercises", help="S3/RustFS object key prefix")
    parser.add_argument("--s3-access-key", type=str, default=None, help="S3/RustFS access key")
    parser.add_argument("--s3-secret-key", type=str, default=None, help="S3/RustFS secret key")
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=None,
        help="Root directory of exercises-dataset containing images/*.jpg and videos/*.gif",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate and simulate without persisting changes")
    parser.add_argument(
        "--overwrite-media",
        action="store_true",
        help="Allow overwriting existing media files on core and extended records",
    )
    parser.add_argument("--redis-host", type=str, default=None, help="Optional Redis host for cache invalidation")
    parser.add_argument("--redis-port", type=int, default=None, help="Optional Redis port")
    parser.add_argument("--redis-db", type=int, default=None, help="Optional Redis DB index")
    parser.add_argument("--redis-password", type=str, default=None, help="Optional Redis password")
    parser.add_argument(
        "--skip-validation",
        action="store_true",
        help="Skip pre-flight zero-trust artifact validation",
    )
    parser.add_argument("--core-snapshot", type=Path, default=None, help="Optional core snapshot JSON for validation")
    parser.add_argument(
        "--calendar-plans",
        type=Path,
        default=DEFAULT_CALENDAR_PLANS_PATH,
        help="Path to services/calendar_plans.json",
    )
    parser.add_argument(
        "--muscle-metadata",
        type=Path,
        default=DEFAULT_MUSCLE_METADATA_PATH,
        help="Path to muscle_metadata.json",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    artifact = json.loads(args.artifact.read_text(encoding="utf-8"))

    report = asyncio.run(
        seed_exercises_catalog(
            artifact,
            db_url=args.db_url,
            media_dir=args.media_dir,
            media_backend=args.media_backend,
            s3_endpoint=args.s3_endpoint,
            s3_bucket=args.s3_bucket,
            s3_prefix=args.s3_prefix,
            s3_access_key=args.s3_access_key,
            s3_secret_key=args.s3_secret_key,
            dataset_root=args.dataset_root,
            dry_run=args.dry_run,
            overwrite_media=args.overwrite_media,
            skip_validation=args.skip_validation,
            core_snapshot_path=args.core_snapshot,
            calendar_plans_path=args.calendar_plans,
            muscle_metadata_path=args.muscle_metadata,
            redis_host=args.redis_host,
            redis_port=args.redis_port,
            redis_db=args.redis_db,
            redis_password=args.redis_password,
        )
    )

    print(
        f"Seed {'(DRY-RUN) ' if report.dry_run else ''}completed: "
        f"core_updated={report.core_updated}, "
        f"extended_inserted={report.extended_inserted}, "
        f"extended_updated={report.extended_updated}, "
        f"skipped_dups={len(report.extended_skipped_duplicates)}, "
        f"images_copied={report.images_copied}, "
        f"gifs_copied={report.gifs_copied}, "
        f"media_preserved={report.media_preserved}, "
        f"media_missing={len(report.media_missing)}, "
        f"sequence_synced={report.sequence_synced}, "
        f"redis_invalidated={report.redis_invalidated}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
