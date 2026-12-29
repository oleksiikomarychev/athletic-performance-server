"""Unit and idempotency tests for scripts/exercises_catalog offline pipeline (tasks 6.1-6.4, 8.2)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
EXERCISES_SERVICE_DIR = REPO_ROOT / "services" / "exercises-service"
if str(EXERCISES_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(EXERCISES_SERVICE_DIR))

from exercises_service.database import Base  # noqa: E402
from exercises_service.models import ExerciseList  # noqa: E402
from exercises_service.services.media_storage import LocalFileMediaStorage  # noqa: E402
from scripts.exercises_catalog.enrich_catalog_llm import (  # noqa: E402
    CoreEnrichmentBatchResponse,
    CoreEnrichmentItem,
    ExtendedEnrichmentBatchResponse,
    ExtendedEnrichmentItem,
    enrich_catalog,
)
from scripts.exercises_catalog.prepare_dataset import prepare_dataset  # noqa: E402
from scripts.exercises_catalog.seed_exercises_catalog import (  # noqa: E402
    POSTGRES_SYNC_SEQUENCE_SQL,
    invalidate_redis_cache,
    seed_catalog_session,
    seed_exercises_catalog,
)
from scripts.exercises_catalog.taxonomy import (  # noqa: E402
    CANONICAL_CORE_FIELDS,
    CANONICAL_EQUIPMENT,
    CATEGORY_TARGET_TO_MUSCLE_GROUP,
    DEFAULT_ATTRIBUTION,
    DEFAULT_CALENDAR_PLANS_PATH,
    DEFAULT_DATASET_ROOT,
    DEFAULT_EXTERNAL_SOURCE,
    DEFAULT_MUSCLE_METADATA_PATH,
    EQUIPMENT_MAP,
    SECONDARY_MUSCLE_MAP,
    clean_exercise_name,
    extract_calendar_plan_exercise_ids,
    load_core_snapshot,
    load_muscle_keys,
    load_valid_muscle_groups,
    map_category_target,
    map_secondary_muscles,
    normalize_equipment,
)
from scripts.exercises_catalog.validate_catalog_artifact import (  # noqa: E402
    main as validate_main,
)
from scripts.exercises_catalog.validate_catalog_artifact import (  # noqa: E402
    validate_catalog_artifact,
    write_validation_report,
)

# Minimal valid JPEG and GIF byte signatures
SAMPLE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
SAMPLE_GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x00\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
CUSTOM_GIF = (
    b"GIF89a\x02\x00\x02\x00\x80\x00\x00\xff\x00\x00\x00\xff\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


def _sample_core_snapshot() -> dict[int, dict[str, Any]]:
    return {
        15: {
            "id": 15,
            "name": "Barbell Bench Press",
            "muscle_group": "Chest",
            "equipment": "barbell",
            "target_muscles": ["PectoralisMajor"],
            "synergist_muscles": ["DeltoidAnterior", "TricepsLongHead", "TricepsLateralHead"],
            "movement_type": "compound",
            "region": "upper",
            "root_exercise_id": 15,
        },
        16: {
            "id": 16,
            "name": "Dumbbell Bench Press",
            "muscle_group": "Chest",
            "equipment": "dumbbells",
            "target_muscles": ["PectoralisMajor"],
            "synergist_muscles": ["DeltoidAnterior", "TricepsLongHead"],
            "movement_type": "compound",
            "region": "upper",
            "root_exercise_id": 15,
        },
        35: {
            "id": 35,
            "name": "Barbell Back Squat",
            "muscle_group": "Quads",
            "equipment": "barbell",
            "target_muscles": ["QuadricepsRectusFemoris", "QuadricepsVastusLateralis"],
            "synergist_muscles": ["GluteusMaximus", "ErectorSpinae"],
            "movement_type": "compound",
            "region": "lower",
            "root_exercise_id": 35,
        },
    }


def _sample_dataset_records() -> list[dict[str, Any]]:
    return [
        {
            "id": "0025",
            "name": "barbell bench press",
            "category": "chest",
            "body_part": "chest",
            "equipment": "barbell",
            "target": "pectorals",
            "secondary_muscles": ["triceps", "shoulders"],
            "instructions": {"en": "Lie on a flat bench and press the barbell up."},
            "instruction_steps": {"en": ["Lie flat on bench.", "Lower bar to chest.", "Press back up."]},
            "media_id": "m0025",
            "image": "images/0025.jpg",
            "gif_url": "videos/0025.gif",
        },
        {
            "id": "0454",
            "name": "ez barbell spider curl",
            "category": "upper arms",
            "body_part": "upper arms",
            "equipment": "ez barbell",
            "target": "biceps",
            "secondary_muscles": ["forearms", "brachialis"],
            "instructions": {"en": "Curl the EZ bar on an incline bench."},
            "instruction_steps": {"en": ["Lean over incline bench.", "Curl EZ bar upward."]},
            "media_id": "m0454",
            "image": "images/0454.jpg",
            "gif_url": "videos/0454.gif",
        },
        {
            "id": "1628",
            "name": "ez barbell spider curl (female)",
            "category": "upper arms",
            "body_part": "upper arms",
            "equipment": "ez barbell",
            "target": "biceps",
            "secondary_muscles": ["forearms"],
            "instructions": {"en": "Curl the EZ bar on an incline bench."},
            "instruction_steps": {"en": ["Lean over incline bench.", "Curl EZ bar upward."]},
            "media_id": "m1628",
            "image": "images/1628.jpg",
            "gif_url": "videos/1628.gif",
        },
        {
            "id": "0999",
            "name": "barbell incline bench press",
            "category": "chest",
            "body_part": "chest",
            "equipment": "barbell",
            "target": "pectorals",
            "secondary_muscles": ["triceps", "shoulders"],
            "instructions": {"en": "Press barbell on an incline bench."},
            "instruction_steps": {"en": ["Set bench to 30 degrees.", "Press bar up."]},
            "media_id": "m0999",
            "image": "images/0999.jpg",
            "gif_url": "videos/0999.gif",
        },
        {
            "id": "3220",
            "name": "astride jumps (male)",
            "category": "cardio",
            "body_part": "cardio",
            "equipment": "stationary bike",
            "target": "cardiovascular system",
            "secondary_muscles": ["calves", "quadriceps"],
            "instructions": {"en": "Perform continuous aerobic conditioning."},
            "instruction_steps": {"en": ["Maintain steady cadence.", "Control breathing."]},
            "media_id": "m3220",
            "image": "images/3220.jpg",
            "gif_url": "videos/3220.gif",
        },
    ]


def _write_dataset_media(dataset_root: Path, external_ids: list[str], *, skip_gifs: set[str] | None = None) -> None:
    skip_gifs = skip_gifs or set()
    (dataset_root / "images").mkdir(parents=True, exist_ok=True)
    (dataset_root / "videos").mkdir(parents=True, exist_ok=True)
    for ext_id in external_ids:
        (dataset_root / "images" / f"{ext_id}.jpg").write_bytes(SAMPLE_JPEG)
        if ext_id not in skip_gifs:
            (dataset_root / "videos" / f"{ext_id}.gif").write_bytes(SAMPLE_GIF)


def _build_valid_artifact(core_snapshot: dict[int, dict[str, Any]]) -> dict[str, Any]:
    core_enrichments = [
        {
            **core_snapshot[15],
            "catalog_tier": "core",
            "equipment_detail": "barbell",
            "external_source": DEFAULT_EXTERNAL_SOURCE,
            "external_id": "0025",
            "media_id": "m0025",
            "source_image_path": "images/0025.jpg",
            "source_gif_path": "videos/0025.gif",
            "attribution": DEFAULT_ATTRIBUTION,
            "name_i18n": {"en": "Barbell Bench Press", "uk": "Жим штанги лежачи"},
            "aliases": ["barbell bench press", "жим лежачи"],
            "instructions": {
                "en": "Lie on a flat bench and press the barbell up.",
                "uk": "Ляжте на горизонтальну лаву та витисніть штангу вгору.",
            },
            "instruction_steps": {
                "en": ["Lie flat on bench.", "Lower bar to chest.", "Press back up."],
                "uk": ["Ляжте на лаву.", "Опустіть штангу до грудей.", "Витисніть вгору."],
            },
        },
        {
            **core_snapshot[16],
            "catalog_tier": "core",
            "equipment_detail": None,
            "external_source": None,
            "external_id": None,
            "media_id": None,
            "source_image_path": None,
            "source_gif_path": None,
            "attribution": None,
            "name_i18n": {"en": "Dumbbell Bench Press", "uk": "Жим гантелей лежачи"},
            "aliases": ["жим гантелей"],
            "instructions": {
                "en": "Press dumbbells from chest level upward.",
                "uk": "Витисніть гантелі від рівня грудей вгору.",
            },
            "instruction_steps": {
                "en": ["Lie flat holding dumbbells.", "Press straight up."],
                "uk": ["Ляжте з гантелями.", "Витисніть вгору."],
            },
        },
        {
            **core_snapshot[35],
            "catalog_tier": "core",
            "equipment_detail": None,
            "external_source": None,
            "external_id": None,
            "media_id": None,
            "source_image_path": None,
            "source_gif_path": None,
            "attribution": None,
            "name_i18n": {"en": "Barbell Back Squat", "uk": "Присідання зі штангою на спині"},
            "aliases": ["присід зі штангою"],
            "instructions": {
                "en": "Squat down with bar on upper back and stand up.",
                "uk": "Присядьте зі штангою на верхній частині спини та підніміться.",
            },
            "instruction_steps": {
                "en": ["Unrack barbell.", "Squat to parallel.", "Drive back up."],
                "uk": ["Зніміть штангу.", "Опустіться до паралелі.", "Підніміться вгору."],
            },
        },
    ]

    extended_exercises = [
        {
            "name": "EZ Barbell Spider Curl",
            "muscle_group": "Biceps",
            "equipment": "barbell",
            "equipment_detail": "ez_barbell",
            "target_muscles": ["BicepsBrachiiShortHead", "BicepsBrachiiLongHead"],
            "synergist_muscles": ["Brachialis", "ForearmFlexors"],
            "movement_type": "isolation",
            "region": "upper",
            "root_exercise_id": 15,
            "external_source": DEFAULT_EXTERNAL_SOURCE,
            "external_id": "0454",
            "media_id": "m0454",
            "source_image_path": "images/0454.jpg",
            "source_gif_path": "videos/0454.gif",
            "attribution": DEFAULT_ATTRIBUTION,
            "catalog_tier": "extended",
            "name_i18n": {"en": "EZ Barbell Spider Curl", "uk": "Павукові згинання з EZ-грифом"},
            "aliases": ["ez barbell spider curl", "ez barbell spider curl (female)"],
            "instructions": {
                "en": "Curl the EZ bar while lying chest-down on an incline bench.",
                "uk": "Виконуйте згинання рук з EZ-грифом лежачи грудьми на похилій лаві.",
            },
            "instruction_steps": {
                "en": ["Lie chest-down on incline bench.", "Curl EZ bar upward."],
                "uk": ["Ляжте грудьми на похилу лаву.", "Зігніть руки з EZ-грифом."],
            },
        },
        {
            "name": "Astride Jumps",
            "muscle_group": "Cardio",
            "equipment": "machine",
            "equipment_detail": "stationary_bike",
            "target_muscles": [],
            "synergist_muscles": [],
            "movement_type": "compound",
            "region": None,
            "root_exercise_id": None,
            "external_source": DEFAULT_EXTERNAL_SOURCE,
            "external_id": "3220",
            "media_id": "m3220",
            "source_image_path": "images/3220.jpg",
            "source_gif_path": "videos/3220.gif",
            "attribution": DEFAULT_ATTRIBUTION,
            "catalog_tier": "extended",
            "name_i18n": {"en": "Astride Jumps", "uk": "Стрибки у сторони"},
            "aliases": ["astride jumps (male)", "astride jumps"],
            "instructions": {
                "en": "Perform rhythmic aerobic conditioning intervals.",
                "uk": "Виконуйте ритмічні аеробні інтервали.",
            },
            "instruction_steps": {
                "en": ["Keep steady cadence.", "Breathe smoothly."],
                "uk": ["Тримайте рівний темп.", "Дихайте спокійно."],
            },
        },
    ]

    return {
        "schema_version": "1.0",
        "external_source": DEFAULT_EXTERNAL_SOURCE,
        "dataset_commit": "7455efa",
        "generated_at": "2026-12-24T12:00:00+00:00",
        "model": "gemini-2.5-flash",
        "core_enrichments": core_enrichments,
        "extended_exercises": extended_exercises,
        "merge_decisions": [
            {
                "external_id": "0025",
                "dataset_name": "Barbell Bench Press",
                "match_status": "exact_match",
                "candidate_core_ids": [15],
                "decision": "merged",
                "merged_core_id": 15,
                "merged_core_name": "Barbell Bench Press",
                "rationale": "Exact movement and barbell equipment match",
            }
        ],
    }


# ---------------------------------------------------------------------------
# Taxonomy & loader tests
# ---------------------------------------------------------------------------


def test_taxonomy_mappings_are_complete_and_valid() -> None:
    muscle_keys = load_muscle_keys(DEFAULT_MUSCLE_METADATA_PATH)
    muscle_groups = load_valid_muscle_groups(DEFAULT_MUSCLE_METADATA_PATH)

    assert len(muscle_keys) == 55
    assert "Cardio" in muscle_groups
    assert len(muscle_groups) == 17  # 16 existing + Cardio

    assert len(EQUIPMENT_MAP) == 28
    for raw_eq, (canonical, detail) in EQUIPMENT_MAP.items():
        assert canonical in CANONICAL_EQUIPMENT, f"Invalid canonical equipment for {raw_eq}"
        assert detail == detail.lower() and " " not in detail
        assert normalize_equipment(raw_eq) == (canonical, detail)

    assert len(CATEGORY_TARGET_TO_MUSCLE_GROUP) == 19
    for category, target in CATEGORY_TARGET_TO_MUSCLE_GROUP:
        res = map_category_target(category, target)
        assert res["muscle_group"] in muscle_groups
        if res["muscle_group"] == "Cardio":
            assert res["target_muscles"] == []
            assert res["region"] is None
        else:
            assert len(res["target_muscles"]) >= 1
            for m in res["target_muscles"]:
                assert m in muscle_keys, f"Invalid target muscle {m} for {(category, target)}"
        assert res["region"] in ("upper", "lower", None)

    assert len(SECONDARY_MUSCLE_MAP) == 40
    for sec_name, mapped_keys in SECONDARY_MUSCLE_MAP.items():
        assert len(mapped_keys) >= 1
        for m in mapped_keys:
            assert m in muscle_keys, f"Invalid secondary muscle {m} for {sec_name}"
        assert map_secondary_muscles([sec_name]) == mapped_keys


def test_real_core_snapshot_covers_all_calendar_plans_ids() -> None:
    core_snapshot = load_core_snapshot()
    cal_ids = extract_calendar_plan_exercise_ids(DEFAULT_CALENDAR_PLANS_PATH)

    assert len(core_snapshot) == 157
    assert len(cal_ids) >= 60
    assert cal_ids.issubset(set(core_snapshot.keys()))


# ---------------------------------------------------------------------------
# Step 6.1: prepare_dataset tests
# ---------------------------------------------------------------------------


def test_prepare_dataset_dedup_cleaning_taxonomy_and_matching() -> None:
    core_snapshot = _sample_core_snapshot()
    prepared, dedup_manifest = prepare_dataset(
        _sample_dataset_records(),
        core_snapshot,
        dataset_commit="7455efa",
    )

    assert prepared["stats"]["input_count"] == 5
    assert prepared["stats"]["deduplicated_count"] == 4
    assert prepared["stats"]["dropped_duplicate_count"] == 1
    assert dedup_manifest["duplicate_group_count"] == 1
    assert dedup_manifest["duplicates"][0]["primary_external_id"] == "0454"
    assert dedup_manifest["duplicates"][0]["dropped_external_ids"] == ["1628"]

    by_id = {r["external_id"]: r for r in prepared["records"]}

    # Exact core match
    bench = by_id["0025"]
    assert bench["name"] == "Barbell Bench Press"
    assert bench["match_status"] == "exact_match"
    assert bench["matched_core_id"] == 15
    assert bench["equipment"] == "barbell"
    assert bench["equipment_detail"] == "barbell"
    assert bench["attribution"] == DEFAULT_ATTRIBUTION

    # Collapsed duplicate preserves both raw names in aliases + EZ acronym
    spider = by_id["0454"]
    assert spider["name"] == "EZ Barbell Spider Curl"
    assert spider["equipment"] == "barbell"
    assert spider["equipment_detail"] == "ez_barbell"
    assert "ez barbell spider curl" in spider["aliases"]
    assert "ez barbell spider curl (female)" in spider["aliases"]
    assert spider["match_status"] == "new_extended"

    # Candidate merge (barbell incline bench press vs Barbell Bench Press)
    incline = by_id["0999"]
    assert incline["match_status"] == "candidate_merge"
    assert incline["matched_core_id"] is None
    assert any(c["core_id"] == 15 for c in incline["match_candidates"])

    # Cardio + (male) stripping
    cardio = by_id["3220"]
    assert cardio["name"] == "Astride Jumps"
    assert "astride jumps (male)" in cardio["aliases"]
    assert cardio["muscle_group"] == "Cardio"
    assert cardio["equipment"] == "machine"
    assert cardio["equipment_detail"] == "stationary_bike"
    assert cardio["default_target_muscles"] == []
    assert cardio["default_synergist_muscles"] == []
    assert cardio["region"] is None


def test_clean_exercise_name_variants() -> None:
    title, aliases = clean_exercise_name("3/4 sit-up (female)")
    assert title == "3/4 Sit-Up"
    assert "3/4 sit-up (female)" in aliases

    title2, aliases2 = clean_exercise_name("ez barbell preacher curl")
    assert title2 == "EZ Barbell Preacher Curl"
    assert "ez barbell preacher curl" in aliases2


def test_prepare_dataset_smoke_on_local_dataset_json() -> None:
    local_json = DEFAULT_DATASET_ROOT / "data" / "exercises.json"
    if not local_json.exists():
        pytest.skip("Local exercises-dataset json not present")
    records = json.loads(local_json.read_text(encoding="utf-8"))
    core_snapshot = load_core_snapshot()
    prepared, dedup_manifest = prepare_dataset(records, core_snapshot, dataset_commit="local")

    assert prepared["stats"]["input_count"] == 1324
    assert prepared["stats"]["dropped_duplicate_count"] == 8
    assert dedup_manifest["duplicate_group_count"] == 8
    assert prepared["stats"]["deduplicated_count"] == 1316
    assert prepared["stats"]["cardio_count"] == 29


# ---------------------------------------------------------------------------
# Step 6.2: enrich_catalog_llm tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_enrich_catalog_llm_checkpoint_resume_and_core_immutability(tmp_path: Path) -> None:
    core_snapshot = _sample_core_snapshot()
    prepared, _ = prepare_dataset(_sample_dataset_records(), core_snapshot, dataset_commit="7455efa")
    checkpoint_path = tmp_path / "checkpoint.jsonl"

    calls: list[tuple[str, str]] = []
    fail_on_second_extended_batch = True

    async def fake_llm(prompt: str, schema_cls: type[Any]) -> Any:
        calls.append((schema_cls.__name__, prompt))
        if schema_cls is ExtendedEnrichmentBatchResponse:
            # Verify prompt injects all 55 muscle keys and valid core root IDs
            assert "PectoralisMajor" in prompt
            assert "Sternocleidomastoid" in prompt
            assert "15: Barbell Bench Press" in prompt

            items: list[ExtendedEnrichmentItem] = []
            if '"external_id": "0025"' in prompt:
                items.append(
                    ExtendedEnrichmentItem(
                        external_id="0025",
                        merge_decision="merge",
                        merge_core_id=15,
                        merge_rationale="Exact barbell bench press match",
                        target_muscles=["PectoralisMajor"],
                        synergist_muscles=["DeltoidAnterior", "TricepsLongHead"],
                        movement_type="compound",
                        region="upper",
                        root_exercise_id=15,
                        name_en="Barbell Bench Press",
                        name_uk="Жим штанги лежачи",
                        instructions_en="Press barbell on flat bench.",
                        instructions_uk="Витискайте штангу на горизонтальній лаві.",
                        instruction_steps_en=["Lie on bench.", "Press up."],
                        instruction_steps_uk=["Ляжте на лаву.", "Витисніть вгору."],
                    )
                )
            if '"external_id": "0454"' in prompt:
                items.append(
                    ExtendedEnrichmentItem(
                        external_id="0454",
                        merge_decision="new",
                        merge_core_id=None,
                        merge_rationale="Distinct EZ-bar spider curl",
                        target_muscles=["BicepsBrachiiShortHead", "BicepsBrachiiLongHead"],
                        synergist_muscles=["Brachialis"],
                        movement_type="isolation",
                        region="upper",
                        root_exercise_id=15,
                        name_en="EZ Barbell Spider Curl",
                        name_uk="Павукові згинання з EZ-грифом",
                        instructions_en="Curl EZ bar on incline bench.",
                        instructions_uk="Згинайте руки з EZ-грифом на похилій лаві.",
                        instruction_steps_en=["Lean on bench.", "Curl up."],
                        instruction_steps_uk=["Спирайтесь на лаву.", "Зігніть руки."],
                    )
                )
            if '"external_id": "0999"' in prompt:
                if fail_on_second_extended_batch:
                    raise RuntimeError("Simulated mid-run network interruption")
                items.append(
                    ExtendedEnrichmentItem(
                        external_id="0999",
                        merge_decision="reject",
                        merge_core_id=None,
                        merge_rationale="Incline press is distinct from flat bench press",
                        target_muscles=["PectoralisMajor"],
                        synergist_muscles=["DeltoidAnterior", "TricepsLongHead"],
                        movement_type="compound",
                        region="upper",
                        root_exercise_id=15,
                        name_en="Barbell Incline Bench Press",
                        name_uk="Жим штанги на похилій лаві",
                        instructions_en="Press barbell on an incline bench.",
                        instructions_uk="Витискайте штангу на похилій лаві.",
                        instruction_steps_en=["Set bench to 30 degrees.", "Press upward."],
                        instruction_steps_uk=["Встановіть лаву 30°.", "Витисніть вгору."],
                    )
                )
            if '"external_id": "3220"' in prompt:
                items.append(
                    ExtendedEnrichmentItem(
                        external_id="3220",
                        merge_decision="new",
                        merge_core_id=None,
                        merge_rationale="Cardio conditioning movement",
                        target_muscles=["QuadricepsRectusFemoris"],  # Should be forced to [] for Cardio!
                        synergist_muscles=["Soleus"],
                        movement_type="compound",
                        region="lower",
                        root_exercise_id=None,
                        name_en="Astride Jumps",
                        name_uk="Стрибки у сторони",
                        instructions_en="Perform continuous aerobic conditioning.",
                        instructions_uk="Виконуйте безперервне кардіо.",
                        instruction_steps_en=["Keep steady pace.", "Control breathing."],
                        instruction_steps_uk=["Тримайте темп.", "Контролюйте дихання."],
                    )
                )
            return ExtendedEnrichmentBatchResponse(items=items)

        if schema_cls is CoreEnrichmentBatchResponse:
            core_items: list[CoreEnrichmentItem] = []
            for cid, uk_name in [
                (15, "Жим штанги лежачи"),
                (16, "Жим гантелей лежачи"),
                (35, "Присідання зі штангою на спині"),
            ]:
                if f'"core_id": {cid}' in prompt:
                    core_items.append(
                        CoreEnrichmentItem(
                            core_id=cid,
                            name_en=core_snapshot[cid]["name"],
                            name_uk=uk_name,
                            instructions_en=f"Perform {core_snapshot[cid]['name']} with control.",
                            instructions_uk=f"Виконуйте {uk_name} підконтрольно.",
                            instruction_steps_en=["Set up safely.", "Execute rep."],
                            instruction_steps_uk=["Прийміть вихідне положення.", "Виконайте повтор."],
                            aliases=[uk_name],
                        )
                    )
            return CoreEnrichmentBatchResponse(items=core_items)

        raise AssertionError(f"Unexpected schema: {schema_cls}")

    # Run 1: fails on second extended batch after checkpointing batch 0
    with pytest.raises(RuntimeError, match="Simulated mid-run network interruption"):
        await enrich_catalog(
            prepared,
            core_snapshot,
            llm_caller=fake_llm,
            checkpoint_path=checkpoint_path,
            batch_size=2,
            concurrency=1,
        )

    assert checkpoint_path.exists()
    first_run_ext_calls = sum(1 for name, _ in calls if name == "ExtendedEnrichmentBatchResponse")
    assert first_run_ext_calls == 2  # batch 0 succeeded, batch 1 failed

    # Run 2: resume from checkpoint -> batch 0 MUST be skipped!
    calls.clear()
    fail_on_second_extended_batch = False
    artifact = await enrich_catalog(
        prepared,
        core_snapshot,
        llm_caller=fake_llm,
        checkpoint_path=checkpoint_path,
        batch_size=2,
        concurrency=1,
    )

    second_run_ext_calls = sum(1 for name, _ in calls if name == "ExtendedEnrichmentBatchResponse")
    assert second_run_ext_calls == 1  # Only batch 1 ran! Batch 0 loaded from JSONL checkpoint.

    # Verify core canonical fields strictly preserved + UK localization added
    assert len(artifact["core_enrichments"]) == 3
    core_by_id = {c["id"]: c for c in artifact["core_enrichments"]}
    for cid, baseline in core_snapshot.items():
        for field_name in CANONICAL_CORE_FIELDS:
            assert core_by_id[cid][field_name] == baseline[field_name]
        assert core_by_id[cid]["name_i18n"]["uk"]
        assert core_by_id[cid]["instructions"]["uk"]
        assert core_by_id[cid]["instruction_steps"]["uk"]

    # Core 15 received matched dataset metadata
    assert core_by_id[15]["external_id"] == "0025"
    assert core_by_id[15]["equipment_detail"] == "barbell"
    assert core_by_id[15]["attribution"] == DEFAULT_ATTRIBUTION

    # Extended exercises: 3 records (0025 merged into core 15)
    ext_by_id = {e["external_id"]: e for e in artifact["extended_exercises"]}
    assert set(ext_by_id.keys()) == {"0454", "0999", "3220"}
    assert ext_by_id["3220"]["muscle_group"] == "Cardio"
    assert ext_by_id["3220"]["target_muscles"] == []
    assert ext_by_id["3220"]["synergist_muscles"] == []
    assert ext_by_id["3220"]["region"] is None

    # Merge decisions recorded both merged (0025) and rejected (0999)
    decisions_by_ext = {m["external_id"]: m for m in artifact["merge_decisions"]}
    assert decisions_by_ext["0025"]["decision"] == "merged"
    assert decisions_by_ext["0025"]["merged_core_id"] == 15
    assert decisions_by_ext["0999"]["decision"] == "rejected"

    # Dry-run after completion reports 0 pending batches
    dry_summary = await enrich_catalog(
        prepared,
        core_snapshot,
        checkpoint_path=checkpoint_path,
        batch_size=2,
        dry_run=True,
    )
    assert dry_summary["dry_run"] is True
    assert dry_summary["extended_batches_pending"] == 0
    assert dry_summary["core_batches_pending"] == 0


# ---------------------------------------------------------------------------
# Step 6.3: validate_catalog_artifact tests
# ---------------------------------------------------------------------------


def test_validate_catalog_artifact_passes_and_writes_reports(tmp_path: Path) -> None:
    core_snapshot = _sample_core_snapshot()
    artifact = _build_valid_artifact(core_snapshot)
    dataset_root = tmp_path / "dataset"
    _write_dataset_media(dataset_root, ["0025", "0454", "3220"])

    result = validate_catalog_artifact(
        artifact,
        core_snapshot=core_snapshot,
        calendar_plan_ids={15, 35},
        valid_muscle_keys=load_muscle_keys(DEFAULT_MUSCLE_METADATA_PATH),
        valid_muscle_groups=load_valid_muscle_groups(DEFAULT_MUSCLE_METADATA_PATH),
        dataset_root=dataset_root,
        skip_media_files=False,
    )
    assert result.ok, result.errors
    assert result.stats["core_count"] == 3
    assert result.stats["extended_count"] == 2
    assert result.stats["cardio_count"] == 1

    md_report = tmp_path / "report.md"
    json_report = tmp_path / "report.json"
    write_validation_report(md_report, artifact, result)
    write_validation_report(json_report, artifact, result)
    assert "PASS" in md_report.read_text(encoding="utf-8")
    assert json.loads(json_report.read_text(encoding="utf-8"))["ok"] is True

    # Test CLI exit codes
    artifact_path = tmp_path / "artifact.json"
    snapshot_path = tmp_path / "core_snapshot.json"
    cal_path = tmp_path / "calendar_plans.json"
    artifact_path.write_text(json.dumps(artifact), encoding="utf-8")
    snapshot_path.write_text(json.dumps(list(core_snapshot.values())), encoding="utf-8")
    cal_path.write_text(json.dumps({"plans": [{"primary_focus_lifts": [15, 35]}]}), encoding="utf-8")

    exit_code = validate_main(
        [
            "--artifact",
            str(artifact_path),
            "--core-snapshot",
            str(snapshot_path),
            "--calendar-plans",
            str(cal_path),
            "--dataset-root",
            str(dataset_root),
            "--report",
            str(tmp_path / "cli_report.md"),
        ]
    )
    assert exit_code == 0


@pytest.mark.parametrize(
    ("mutator_name", "expected_error_substring"),
    [
        ("invalid_muscle_key", "invalid target_muscles keys"),
        ("invalid_equipment", "not in canonical set"),
        ("cardio_non_empty_targets", "Cardio exercise must have empty target_muscles"),
        ("mutated_core_field", "canonical field 'muscle_group' mutated"),
        ("missing_calendar_plan_id", "Missing calendar_plans.json exercise_definition_ids"),
        ("root_cycle", "cyclic root_exercise_id chain"),
        ("invalid_extended_root", "invalid root_exercise_id=9999"),
        ("empty_uk_translation", "name_i18n.uk must be a non-empty string"),
        ("empty_uk_steps", "instruction_steps.uk must be a non-empty list"),
        ("duplicate_external_id", "duplicate (external_source, external_id)"),
        ("missing_media_file", "missing gif file"),
    ],
)
def test_validate_catalog_artifact_rejects_invariant_violations(
    tmp_path: Path,
    mutator_name: str,
    expected_error_substring: str,
) -> None:
    core_snapshot = _sample_core_snapshot()
    artifact = copy.deepcopy(_build_valid_artifact(core_snapshot))
    calendar_plan_ids = {15, 35}
    dataset_root = tmp_path / "dataset"
    _write_dataset_media(dataset_root, ["0025", "0454", "3220"])

    if mutator_name == "invalid_muscle_key":
        artifact["extended_exercises"][0]["target_muscles"] = ["NotARealMuscle"]
    elif mutator_name == "invalid_equipment":
        artifact["extended_exercises"][0]["equipment"] = "kettlebell"
    elif mutator_name == "cardio_non_empty_targets":
        artifact["extended_exercises"][1]["target_muscles"] = ["Soleus"]
    elif mutator_name == "mutated_core_field":
        artifact["core_enrichments"][0]["muscle_group"] = "Shoulders"
    elif mutator_name == "missing_calendar_plan_id":
        calendar_plan_ids = {15, 35, 99}
    elif mutator_name == "root_cycle":
        core_snapshot[15]["root_exercise_id"] = 16
        core_snapshot[16]["root_exercise_id"] = 15
        artifact["core_enrichments"][0]["root_exercise_id"] = 16
        artifact["core_enrichments"][1]["root_exercise_id"] = 15
    elif mutator_name == "invalid_extended_root":
        artifact["extended_exercises"][0]["root_exercise_id"] = 9999
    elif mutator_name == "empty_uk_translation":
        artifact["extended_exercises"][0]["name_i18n"]["uk"] = "   "
    elif mutator_name == "empty_uk_steps":
        artifact["core_enrichments"][1]["instruction_steps"]["uk"] = []
    elif mutator_name == "duplicate_external_id":
        artifact["extended_exercises"][0]["external_id"] = "0025"  # collides with core 15
    elif mutator_name == "missing_media_file":
        (dataset_root / "videos" / "0454.gif").unlink()
    else:
        raise AssertionError(f"Unknown mutator {mutator_name}")

    result = validate_catalog_artifact(
        artifact,
        core_snapshot=core_snapshot,
        calendar_plan_ids=calendar_plan_ids,
        valid_muscle_keys=load_muscle_keys(DEFAULT_MUSCLE_METADATA_PATH),
        valid_muscle_groups=load_valid_muscle_groups(DEFAULT_MUSCLE_METADATA_PATH),
        dataset_root=dataset_root,
        skip_media_files=False,
    )
    assert not result.ok
    assert any(expected_error_substring in err for err in result.errors), result.errors


# ---------------------------------------------------------------------------
# Step 6.4 & 8.2: seed_exercises_catalog tests (idempotency, custom media, partial failure)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_seed_exercises_catalog_idempotent_and_protects_core_custom_media(tmp_path: Path) -> None:
    core_snapshot = _sample_core_snapshot()
    artifact = _build_valid_artifact(core_snapshot)

    dataset_root = tmp_path / "dataset"
    _write_dataset_media(dataset_root, ["0025", "0454", "3220"])
    media_dir = tmp_path / "media"
    storage = LocalFileMediaStorage(media_dir)

    snapshot_path = tmp_path / "core_snapshot.json"
    cal_path = tmp_path / "calendar_plans.json"
    snapshot_path.write_text(json.dumps(list(core_snapshot.values())), encoding="utf-8")
    cal_path.write_text(json.dumps({"plans": [{"primary_focus_lifts": [15, 35]}]}), encoding="utf-8")

    db_file = tmp_path / "test_catalog.db"
    db_url = f"sqlite+aiosqlite:///{db_file}"
    engine = create_async_engine(db_url, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    # Pre-seed existing core rows (with custom gif_url + animation.gif on core ID 15, missing image_url!)
    storage.save_gif(15, CUSTOM_GIF)
    async with session_factory() as session:
        for cid, rec in core_snapshot.items():
            session.add(
                ExerciseList(
                    id=cid,
                    name=rec["name"],
                    muscle_group=rec["muscle_group"],
                    equipment=rec["equipment"],
                    target_muscles=rec["target_muscles"],
                    synergist_muscles=rec["synergist_muscles"],
                    movement_type=rec["movement_type"],
                    region=rec["region"],
                    root_exercise_id=rec["root_exercise_id"],
                    catalog_tier="core",
                    gif_url="/exercises/definitions/15/media/gif" if cid == 15 else None,
                    image_url=None,
                )
            )
        await session.commit()

    # Dry-run MUST leave DB untouched and not copy files
    dry_report = await seed_exercises_catalog(
        artifact,
        session_factory=session_factory,
        media_dir=media_dir,
        dataset_root=dataset_root,
        dry_run=True,
        core_snapshot_path=snapshot_path,
        calendar_plans_path=cal_path,
    )
    assert dry_report.dry_run is True
    assert dry_report.core_updated == 3
    assert dry_report.extended_inserted == 2
    assert storage.get_image(15) is None
    async with session_factory() as session:
        count_after_dry = await session.scalar(select(func.count(ExerciseList.id)))
        assert count_after_dry == 3

    # First real run
    report1 = await seed_exercises_catalog(
        artifact,
        session_factory=session_factory,
        media_dir=media_dir,
        dataset_root=dataset_root,
        dry_run=False,
        core_snapshot_path=snapshot_path,
        calendar_plans_path=cal_path,
    )
    assert report1.core_updated == 3
    assert report1.extended_inserted == 2
    assert report1.extended_updated == 0
    assert report1.images_copied == 3  # core 15 + extended 0454 + extended 3220
    assert report1.gifs_copied == 2  # extended 0454 + extended 3220 (core 15 custom GIF protected!)
    assert report1.media_preserved == 1

    # Verify DB state after run 1
    async with session_factory() as session:
        rows_run1 = list((await session.execute(select(ExerciseList).order_by(ExerciseList.id))).scalars().all())
    assert len(rows_run1) == 5
    by_id_1 = {r.id: r for r in rows_run1}

    # Core 15 canonical fields untouched, localization + search_text populated, custom GIF untouched, image backfilled
    c15 = by_id_1[15]
    assert c15.name == "Barbell Bench Press"
    assert c15.muscle_group == "Chest"
    assert c15.equipment == "barbell"
    assert c15.target_muscles == ["PectoralisMajor"]
    assert c15.catalog_tier == "core"
    assert c15.name_i18n == {"en": "Barbell Bench Press", "uk": "Жим штанги лежачи"}
    assert c15.attribution == DEFAULT_ATTRIBUTION
    assert c15.search_text and "жим штанги лежачи" in c15.search_text
    assert c15.image_url == "/exercises/definitions/15/media/image"
    assert c15.gif_url == "/exercises/definitions/15/media/gif"
    assert storage.get_image(15) is not None
    assert storage.get_image(15)[0].read_bytes() == SAMPLE_JPEG
    assert storage.get_gif(15) is not None
    assert storage.get_gif(15)[0].read_bytes() == CUSTOM_GIF  # Custom GIF preserved!

    # Extended exercises received IDs > max(core_id) == 35 and media files + attribution
    ext_rows_1 = [r for r in rows_run1 if r.catalog_tier == "extended"]
    assert len(ext_rows_1) == 2
    for ext in ext_rows_1:
        assert ext.id > 35
        assert ext.attribution == DEFAULT_ATTRIBUTION
        assert ext.image_url == f"/exercises/definitions/{ext.id}/media/image"
        assert ext.gif_url == f"/exercises/definitions/{ext.id}/media/gif"
        assert storage.get_image(ext.id) is not None
        assert storage.get_gif(ext.id) is not None
        assert ext.search_text

    cardio_row = next(r for r in ext_rows_1 if r.external_id == "3220")
    assert cardio_row.muscle_group == "Cardio"
    assert cardio_row.target_muscles == []
    assert cardio_row.region is None

    # Second run MUST be 100% idempotent
    report2 = await seed_exercises_catalog(
        artifact,
        session_factory=session_factory,
        media_dir=media_dir,
        dataset_root=dataset_root,
        dry_run=False,
        core_snapshot_path=snapshot_path,
        calendar_plans_path=cal_path,
    )
    assert report2.core_updated == 3
    assert report2.extended_inserted == 0
    assert report2.extended_updated == 2
    assert report2.images_copied == 0
    assert report2.gifs_copied == 0

    async with session_factory() as session:
        rows_run2 = list((await session.execute(select(ExerciseList).order_by(ExerciseList.id))).scalars().all())
    assert [r.id for r in rows_run2] == [r.id for r in rows_run1]
    assert len(rows_run2) == 5
    assert storage.get_gif(15)[0].read_bytes() == CUSTOM_GIF

    await engine.dispose()


@pytest.mark.asyncio
async def test_seed_partial_media_failure_does_not_publish_broken_urls(tmp_path: Path) -> None:
    core_snapshot = _sample_core_snapshot()
    artifact = _build_valid_artifact(core_snapshot)

    dataset_root = tmp_path / "dataset"
    # Omit 0454.gif to simulate missing/failed source media
    _write_dataset_media(dataset_root, ["0025", "0454", "3220"], skip_gifs={"0454"})
    media_dir = tmp_path / "media"

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'partial.db'}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        for cid, rec in core_snapshot.items():
            session.add(ExerciseList(id=cid, name=rec["name"], catalog_tier="core"))
        await session.commit()

    report = await seed_exercises_catalog(
        artifact,
        session_factory=session_factory,
        media_dir=media_dir,
        dataset_root=dataset_root,
        skip_validation=True,
    )
    assert any("0454.gif" in item for item in report.media_missing)

    async with session_factory() as session:
        spider = (await session.execute(select(ExerciseList).where(ExerciseList.external_id == "0454"))).scalar_one()
    # Image succeeded -> published; GIF missing -> NOT published (no broken URL!)
    assert spider.image_url == f"/exercises/definitions/{spider.id}/media/image"
    assert spider.gif_url is None

    await engine.dispose()


@pytest.mark.asyncio
async def test_seed_blocks_invalid_artifact_before_touching_db(tmp_path: Path) -> None:
    core_snapshot = _sample_core_snapshot()
    artifact = copy.deepcopy(_build_valid_artifact(core_snapshot))
    artifact["extended_exercises"][0]["equipment"] = "invalid_gear"

    snapshot_path = tmp_path / "core_snapshot.json"
    cal_path = tmp_path / "calendar_plans.json"
    snapshot_path.write_text(json.dumps(list(core_snapshot.values())), encoding="utf-8")
    cal_path.write_text(json.dumps({"plans": [{"primary_focus_lifts": [15, 35]}]}), encoding="utf-8")

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'blocked.db'}", future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    with pytest.raises(ValueError, match="zero-trust validation"):
        await seed_exercises_catalog(
            artifact,
            session_factory=session_factory,
            core_snapshot_path=snapshot_path,
            calendar_plans_path=cal_path,
        )

    async with session_factory() as session:
        count = await session.scalar(select(func.count(ExerciseList.id)))
        assert count == 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_sequence_sync_sql_and_redis_offline_graceful(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (
        POSTGRES_SYNC_SEQUENCE_SQL
        == "SELECT setval(pg_get_serial_sequence('exercise_list', 'id'), COALESCE((SELECT MAX(id) FROM exercise_list), 1))"
    )

    # Verify Postgres sequence sync statement executes when session dialect is postgresql
    executed_sql: list[str] = []

    class _FakeScalarResult:
        def scalars(self) -> _FakeScalarResult:
            return self

        def all(self) -> list[Any]:
            return []

    class _FakePostgresSession:
        def get_bind(self) -> Any:
            return type("Bind", (), {"dialect": type("Dialect", (), {"name": "postgresql"})()})()

        async def get(self, _model: Any, _pk: int) -> None:
            return None

        async def execute(self, stmt: Any) -> _FakeScalarResult:
            executed_sql.append(str(stmt))
            return _FakeScalarResult()

        def add(self, _obj: Any) -> None:
            pass

        async def flush(self) -> None:
            pass

        async def commit(self) -> None:
            pass

        async def rollback(self) -> None:
            pass

    report = await seed_catalog_session(
        _FakePostgresSession(),  # type: ignore[arg-type]
        {"core_enrichments": [], "extended_exercises": []},
        dry_run=False,
    )
    assert report.sequence_synced is True
    assert POSTGRES_SYNC_SEQUENCE_SQL in executed_sql

    # Verify Redis invalidation fails gracefully when unreachable
    monkeypatch.delenv("EXERCISES_REDIS_HOST", raising=False)
    assert await invalidate_redis_cache([15]) is False
    assert await invalidate_redis_cache([15], redis_host="127.0.0.1", redis_port=1) is False
