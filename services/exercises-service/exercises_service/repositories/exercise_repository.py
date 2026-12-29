from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import case, delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from exercises_service.models import ExerciseList


def _get_dialect_name(db: AsyncSession) -> str:
    """Safely resolve SQLAlchemy dialect name from an AsyncSession."""
    bind = getattr(db, "bind", None)
    if bind is not None and getattr(bind, "dialect", None) is not None:
        return str(bind.dialect.name)

    sync_session = getattr(db, "sync_session", None)
    if sync_session is not None:
        try:
            sync_bind = sync_session.get_bind()
            if sync_bind is not None and getattr(sync_bind, "dialect", None) is not None:
                return str(sync_bind.dialect.name)
        except Exception:
            pass

    try:
        get_bind = getattr(db, "get_bind", None)
        if callable(get_bind):
            resolved = get_bind()
            if resolved is not None and getattr(resolved, "dialect", None) is not None:
                return str(resolved.dialect.name)
    except Exception:
        pass

    return ""


def _normalize_filter_list(values: Iterable[str] | None) -> list[str]:
    if not values:
        return []
    return [v.strip().lower() for v in values if isinstance(v, str) and v.strip()]


def build_search_text(
    name: str | None,
    name_i18n: dict[str, str] | None = None,
    aliases: Iterable[str] | None = None,
    equipment_detail: str | None = None,
) -> str:
    """Build normalized, deduplicated lowercase search text for catalog lookup."""
    parts: list[str] = []
    seen: set[str] = set()

    def _add(value: str | None) -> None:
        if not value or not isinstance(value, str):
            return
        normalized = " ".join(value.strip().lower().split())
        if normalized and normalized not in seen:
            seen.add(normalized)
            parts.append(normalized)

    _add(name)

    if isinstance(name_i18n, dict):
        for localized in name_i18n.values():
            _add(localized)

    if aliases is not None and not isinstance(aliases, (str, bytes)):
        for alias in aliases:
            _add(alias)

    if equipment_detail and isinstance(equipment_detail, str):
        _add(equipment_detail)
        if "_" in equipment_detail:
            _add(equipment_detail.replace("_", " "))

    return " ".join(parts)


def _filter_exercise_fields(
    payload: dict[str, Any],
    *,
    exclude: set[str] | None = None,
) -> dict[str, Any]:
    """Keep only valid ExerciseList column names from payload."""
    valid_columns = set(ExerciseList.__table__.columns.keys())
    if exclude:
        valid_columns -= exclude
    return {key: value for key, value in payload.items() if key in valid_columns}


class ExerciseRepository:
    """Repository for CRUD operations on exercise definitions."""

    @staticmethod
    async def list_exercise_definitions(
        db: AsyncSession,
        ids: list[int] | None = None,
        limit: int | None = None,
        offset: int = 0,
        muscle_groups: list[str] | None = None,
        equipment_types: list[str] | None = None,
        search: str | None = None,
        equipment_details: list[str] | None = None,
        movement_types: list[str] | None = None,
        regions: list[str] | None = None,
        catalog_tiers: list[str] | None = None,
        include_instructions: bool = True,
    ) -> list[ExerciseList]:
        """List exercise definitions matching query parameters."""
        query = select(ExerciseList)

        if not include_instructions:
            query = query.options(
                defer(ExerciseList.instructions),
                defer(ExerciseList.instruction_steps),
            )

        if ids:
            query = query.where(ExerciseList.id.in_(ids))

        normalized_mg = _normalize_filter_list(muscle_groups)
        if normalized_mg:
            query = query.where(func.lower(ExerciseList.muscle_group).in_(normalized_mg))

        normalized_eq = _normalize_filter_list(equipment_types)
        if normalized_eq:
            query = query.where(func.lower(ExerciseList.equipment).in_(normalized_eq))

        normalized_eqd = _normalize_filter_list(equipment_details)
        if normalized_eqd:
            query = query.where(func.lower(ExerciseList.equipment_detail).in_(normalized_eqd))

        normalized_mt = _normalize_filter_list(movement_types)
        if normalized_mt:
            query = query.where(func.lower(ExerciseList.movement_type).in_(normalized_mt))

        normalized_reg = _normalize_filter_list(regions)
        if normalized_reg:
            query = query.where(func.lower(ExerciseList.region).in_(normalized_reg))

        normalized_ct = _normalize_filter_list(catalog_tiers)
        if normalized_ct:
            query = query.where(func.lower(ExerciseList.catalog_tier).in_(normalized_ct))

        q = search.strip() if isinstance(search, str) else ""
        if q:
            q_lower = q.lower()
            dialect_name = _get_dialect_name(db)
            tier_rank = case((ExerciseList.catalog_tier == "core", 0), else_=1)

            if dialect_name == "postgresql":
                if len(q) >= 3:
                    await db.execute(text("SET LOCAL pg_trgm.similarity_threshold = 0.1"))
                    query = query.where(
                        or_(
                            ExerciseList.search_text.op("%")(q_lower),
                            ExerciseList.search_text.ilike(f"%{q_lower}%"),
                            ExerciseList.name.ilike(f"%{q}%"),
                        )
                    )
                else:
                    query = query.where(
                        or_(
                            ExerciseList.search_text.ilike(f"%{q_lower}%"),
                            ExerciseList.name.ilike(f"%{q}%"),
                        )
                    )
                similarity_expr = func.similarity(
                    func.coalesce(ExerciseList.search_text, func.lower(ExerciseList.name)),
                    q_lower,
                )
                query = query.order_by(tier_rank, similarity_expr.desc(), ExerciseList.id.asc())
            else:
                query = query.where(
                    or_(
                        func.lower(func.coalesce(ExerciseList.search_text, "")).contains(q_lower),
                        func.lower(ExerciseList.name).contains(q_lower),
                        ExerciseList.name.contains(q),
                    )
                )
                query = query.order_by(tier_rank, ExerciseList.id.asc())
        else:
            query = query.order_by(ExerciseList.id.asc())

        if limit is not None:
            query = query.limit(limit)
        if offset:
            query = query.offset(offset)

        result = await db.execute(query)
        return list(result.scalars().all())

    @staticmethod
    async def get_exercise_definition(db: AsyncSession, exercise_list_id: int) -> ExerciseList | None:
        """Get an exercise definition by primary key ID."""
        return await db.get(ExerciseList, exercise_list_id)

    @staticmethod
    async def get_exercise_definition_by_name(db: AsyncSession, name: str) -> ExerciseList | None:
        """Get an exercise definition by its exact name."""
        query = select(ExerciseList).where(ExerciseList.name == name)
        result = await db.execute(query)
        return result.scalars().first()

    @staticmethod
    async def get_exercise_definitions_by_names(db: AsyncSession, names: list[str]) -> list[ExerciseList]:
        """Get multiple exercise definitions by their names."""
        if not names:
            return []
        query = select(ExerciseList).where(ExerciseList.name.in_(names))
        result = await db.execute(query)
        return list(result.scalars().all())

    @staticmethod
    async def batch_upsert_exercise_definitions(
        db: AsyncSession, exercises: list[dict[str, Any]]
    ) -> list[ExerciseList]:
        """Batch upsert exercise definitions by matching names."""
        if not exercises:
            return []

        names = [item.get("name") for item in exercises if item.get("name")]
        existing = await ExerciseRepository.get_exercise_definitions_by_names(db, names)
        existing_by_name = {e.name: e for e in existing}

        result_items: list[ExerciseList] = []
        for payload in exercises:
            name = payload.get("name")
            if name and name in existing_by_name:
                db_item = existing_by_name[name]
                filtered = _filter_exercise_fields(payload, exclude={"id"})
                for key, value in filtered.items():
                    if key == "catalog_tier" and value is None:
                        continue
                    setattr(db_item, key, value)
                if not filtered.get("search_text"):
                    db_item.search_text = build_search_text(
                        db_item.name,
                        db_item.name_i18n,
                        db_item.aliases,
                        db_item.equipment_detail,
                    )
                result_items.append(db_item)
            else:
                filtered = _filter_exercise_fields(payload)
                if filtered.get("catalog_tier") is None:
                    filtered.pop("catalog_tier", None)
                if not filtered.get("search_text"):
                    filtered["search_text"] = build_search_text(
                        filtered.get("name"),
                        filtered.get("name_i18n"),
                        filtered.get("aliases"),
                        filtered.get("equipment_detail"),
                    )
                db_item = ExerciseList(**filtered)
                db.add(db_item)
                if name:
                    existing_by_name[name] = db_item
                result_items.append(db_item)

        await db.flush()
        return result_items

    @staticmethod
    async def create_exercise_definition(db: AsyncSession, exercise: dict[str, Any]) -> ExerciseList:
        """Create a new exercise definition."""
        filtered = _filter_exercise_fields(exercise)
        if filtered.get("catalog_tier") is None:
            filtered.pop("catalog_tier", None)
        if not filtered.get("search_text"):
            filtered["search_text"] = build_search_text(
                filtered.get("name"),
                filtered.get("name_i18n"),
                filtered.get("aliases"),
                filtered.get("equipment_detail"),
            )
        db_exercise = ExerciseList(**filtered)
        db.add(db_exercise)
        await db.flush()
        await db.refresh(db_exercise)
        return db_exercise

    @staticmethod
    async def delete_exercise_definition(db: AsyncSession, exercise_list_id: int) -> bool:
        """Delete an exercise definition by ID."""
        stmt_definition = delete(ExerciseList).where(ExerciseList.id == exercise_list_id)
        result = await db.execute(stmt_definition)
        await db.flush()
        return (result.rowcount or 0) > 0

    @staticmethod
    async def update_exercise_definition(
        db: AsyncSession,
        db_exercise: ExerciseList | int,
        update_data: dict[str, Any],
    ) -> ExerciseList:
        """Update an existing exercise definition."""
        if isinstance(db_exercise, int):
            ex_id = db_exercise
            found = await ExerciseRepository.get_exercise_definition(db, ex_id)
            if not found:
                raise ValueError(f"Exercise definition with id {ex_id} not found")
            db_exercise = found

        filtered = _filter_exercise_fields(update_data, exclude={"id"})
        for key, value in filtered.items():
            if key == "catalog_tier" and value is None:
                continue
            setattr(db_exercise, key, value)
        if not filtered.get("search_text"):
            db_exercise.search_text = build_search_text(
                db_exercise.name,
                db_exercise.name_i18n,
                db_exercise.aliases,
                db_exercise.equipment_detail,
            )
        await db.flush()
        await db.refresh(db_exercise)
        return db_exercise
