"""Step 6.3: Zero-trust validator for the enriched exercises catalog artifact."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .taxonomy import (
    CANONICAL_CORE_FIELDS,
    CANONICAL_EQUIPMENT,
    DEFAULT_CALENDAR_PLANS_PATH,
    DEFAULT_DATASET_ROOT,
    DEFAULT_MUSCLE_METADATA_PATH,
    VALID_MOVEMENT_TYPES,
    VALID_REGIONS,
    extract_calendar_plan_exercise_ids,
    load_core_snapshot,
    load_muscle_keys,
    load_valid_muscle_groups,
    resolve_dataset_media_relpaths,
)


@dataclass
class ValidationResult:
    """Result of zero-trust validation against catalog invariants."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


def _validate_bilingual_text(
    obj: Any,
    *,
    field_name: str,
    label: str,
    errors: list[str],
) -> None:
    if not isinstance(obj, dict):
        errors.append(f"{label}: {field_name} must be a dict with 'en' and 'uk'")
        return
    for lang in ("en", "uk"):
        val = obj.get(lang)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{label}: {field_name}.{lang} must be a non-empty string")


def _validate_bilingual_steps(
    obj: Any,
    *,
    field_name: str,
    label: str,
    errors: list[str],
) -> None:
    if not isinstance(obj, dict):
        errors.append(f"{label}: {field_name} must be a dict with 'en' and 'uk' lists")
        return
    for lang in ("en", "uk"):
        steps = obj.get(lang)
        if not isinstance(steps, list) or not steps:
            errors.append(f"{label}: {field_name}.{lang} must be a non-empty list of strings")
            continue
        if any(not isinstance(step, str) or not step.strip() for step in steps):
            errors.append(f"{label}: {field_name}.{lang} contains empty or non-string steps")


def _resolve_existing_media_file(dataset_root: Path, relpath: str | None) -> Path | None:
    if not relpath:
        return None
    candidates = [dataset_root / relpath, dataset_root / "data" / relpath]
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def validate_catalog_artifact(
    artifact: dict[str, Any],
    *,
    core_snapshot: dict[int, dict[str, Any]],
    calendar_plan_ids: set[int],
    valid_muscle_keys: set[str],
    valid_muscle_groups: set[str],
    dataset_root: Path | None = None,
    skip_media_files: bool = False,
) -> ValidationResult:
    """Validate an enriched catalog artifact against all zero-trust invariants."""
    errors: list[str] = []
    warnings: list[str] = []

    core_enrichments = artifact.get("core_enrichments")
    extended_exercises = artifact.get("extended_exercises")
    if not isinstance(core_enrichments, list):
        errors.append("artifact.core_enrichments must be a list")
        core_enrichments = []
    if not isinstance(extended_exercises, list):
        errors.append("artifact.extended_exercises must be a list")
        extended_exercises = []

    seen_core_ids: dict[int, dict[str, Any]] = {}
    seen_external_keys: dict[tuple[str, str], str] = {}

    # 1. Validate core_enrichments & immutability against core_snapshot
    for idx, rec in enumerate(core_enrichments):
        if not isinstance(rec, dict):
            errors.append(f"core_enrichments[{idx}] must be an object")
            continue

        raw_id = rec.get("id")
        if not isinstance(raw_id, int) or isinstance(raw_id, bool):
            errors.append(f"core_enrichments[{idx}]: missing or non-integer 'id'")
            continue
        label = f"core[id={raw_id}]"

        if raw_id in seen_core_ids:
            errors.append(f"{label}: duplicate core id in core_enrichments")
            continue
        seen_core_ids[raw_id] = rec

        if raw_id not in core_snapshot:
            errors.append(f"{label}: id does not exist in core_snapshot")
        else:
            baseline = core_snapshot[raw_id]
            for field_name in CANONICAL_CORE_FIELDS:
                actual = rec.get(field_name)
                expected = baseline.get(field_name)
                if actual != expected:
                    errors.append(
                        f"{label}: canonical field '{field_name}' mutated (expected {expected!r}, got {actual!r})"
                    )

        if rec.get("catalog_tier") != "core":
            errors.append(f"{label}: catalog_tier must be 'core', got {rec.get('catalog_tier')!r}")

        _validate_record_common(
            rec,
            label=label,
            is_core=True,
            valid_muscle_keys=valid_muscle_keys,
            valid_muscle_groups=valid_muscle_groups,
            seen_external_keys=seen_external_keys,
            dataset_root=dataset_root,
            skip_media_files=skip_media_files,
            errors=errors,
        )

    # Check completeness against core_snapshot and calendar_plans.json
    missing_core_ids = sorted(set(core_snapshot.keys()) - set(seen_core_ids.keys()))
    if missing_core_ids:
        errors.append(f"Missing core_snapshot IDs in core_enrichments: {missing_core_ids}")

    missing_plan_ids = sorted(calendar_plan_ids - set(seen_core_ids.keys()))
    if missing_plan_ids:
        errors.append(f"Missing calendar_plans.json exercise_definition_ids in core_enrichments: {missing_plan_ids}")

    # 2. Validate root_exercise_id graph on core (must be valid references and free of multi-node cycles)
    all_core_ids = set(seen_core_ids.keys())
    for cid, rec in seen_core_ids.items():
        root_id = rec.get("root_exercise_id")
        if root_id is None:
            continue
        if not isinstance(root_id, int) or isinstance(root_id, bool) or root_id not in all_core_ids:
            errors.append(f"core[id={cid}]: invalid root_exercise_id={root_id!r}")
            continue
        # Detect multi-node cycle (self-root cid == root_id is the canonical root marker in core catalog)
        visited: set[int] = {cid}
        cursor = cid
        while True:
            nxt = seen_core_ids[cursor].get("root_exercise_id")
            if nxt is None or nxt == cursor:
                break
            if not isinstance(nxt, int) or nxt not in seen_core_ids:
                break
            if nxt in visited:
                errors.append(f"core[id={cid}]: cyclic root_exercise_id chain detected involving id={nxt}")
                break
            visited.add(nxt)
            cursor = nxt

    # 3. Validate extended_exercises
    cardio_count = 0
    for idx, rec in enumerate(extended_exercises):
        if not isinstance(rec, dict):
            errors.append(f"extended_exercises[{idx}] must be an object")
            continue

        ext_source = rec.get("external_source")
        ext_id = rec.get("external_id")
        label = f"extended[{idx}, external_id={ext_id!r}]"

        if not isinstance(ext_source, str) or not ext_source.strip():
            errors.append(f"{label}: extended exercise must have non-empty external_source")
        if not isinstance(ext_id, str) or not ext_id.strip():
            errors.append(f"{label}: extended exercise must have non-empty external_id")

        if rec.get("catalog_tier") != "extended":
            errors.append(f"{label}: catalog_tier must be 'extended', got {rec.get('catalog_tier')!r}")

        if rec.get("muscle_group") == "Cardio":
            cardio_count += 1

        root_id = rec.get("root_exercise_id")
        if root_id is not None and (
            not isinstance(root_id, int) or isinstance(root_id, bool) or root_id not in all_core_ids
        ):
            errors.append(f"{label}: invalid root_exercise_id={root_id!r} (must be null or an existing core ID)")

        _validate_record_common(
            rec,
            label=label,
            is_core=False,
            valid_muscle_keys=valid_muscle_keys,
            valid_muscle_groups=valid_muscle_groups,
            seen_external_keys=seen_external_keys,
            dataset_root=dataset_root,
            skip_media_files=skip_media_files,
            errors=errors,
        )

    merge_decisions = artifact.get("merge_decisions") or []
    stats = {
        "core_count": len(seen_core_ids),
        "extended_count": len(extended_exercises),
        "cardio_count": cardio_count,
        "calendar_plan_ids_checked": len(calendar_plan_ids),
        "matched_core_count": sum(1 for r in seen_core_ids.values() if r.get("external_id")),
        "merge_decisions_count": len(merge_decisions) if isinstance(merge_decisions, list) else 0,
        "error_count": len(errors),
    }
    return ValidationResult(errors=errors, warnings=warnings, stats=stats)


def _validate_record_common(
    rec: dict[str, Any],
    *,
    label: str,
    is_core: bool,
    valid_muscle_keys: set[str],
    valid_muscle_groups: set[str],
    seen_external_keys: dict[tuple[str, str], str],
    dataset_root: Path | None,
    skip_media_files: bool,
    errors: list[str],
) -> None:
    name = rec.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append(f"{label}: name must be a non-empty string")

    equipment = rec.get("equipment")
    if equipment not in CANONICAL_EQUIPMENT:
        errors.append(f"{label}: equipment={equipment!r} not in canonical set {sorted(CANONICAL_EQUIPMENT)}")

    muscle_group = rec.get("muscle_group")
    if muscle_group not in valid_muscle_groups:
        errors.append(f"{label}: invalid muscle_group={muscle_group!r}")

    target_muscles = rec.get("target_muscles")
    synergist_muscles = rec.get("synergist_muscles")
    if not isinstance(target_muscles, list):
        errors.append(f"{label}: target_muscles must be a list")
        target_muscles = []
    if not isinstance(synergist_muscles, list):
        errors.append(f"{label}: synergist_muscles must be a list")
        synergist_muscles = []

    invalid_targets = [m for m in target_muscles if m not in valid_muscle_keys]
    if invalid_targets:
        errors.append(f"{label}: invalid target_muscles keys {invalid_targets}")

    invalid_synergists = [m for m in synergist_muscles if m not in valid_muscle_keys]
    if invalid_synergists:
        errors.append(f"{label}: invalid synergist_muscles keys {invalid_synergists}")

    if muscle_group == "Cardio":
        if target_muscles:
            errors.append(f"{label}: Cardio exercise must have empty target_muscles, got {target_muscles!r}")
        if rec.get("region") is not None:
            errors.append(f"{label}: Cardio exercise must have region=None, got {rec.get('region')!r}")
    elif not target_muscles:
        errors.append(f"{label}: non-Cardio exercise must have non-empty target_muscles")

    movement_type = rec.get("movement_type")
    if (not is_core or movement_type is not None) and movement_type not in VALID_MOVEMENT_TYPES:
        errors.append(f"{label}: invalid movement_type={movement_type!r}")

    region = rec.get("region")
    if region is not None and region not in VALID_REGIONS:
        errors.append(f"{label}: invalid region={region!r}")

    # Bilingual localization completeness
    _validate_bilingual_text(rec.get("name_i18n"), field_name="name_i18n", label=label, errors=errors)
    _validate_bilingual_text(rec.get("instructions"), field_name="instructions", label=label, errors=errors)
    _validate_bilingual_steps(
        rec.get("instruction_steps"),
        field_name="instruction_steps",
        label=label,
        errors=errors,
    )

    # Duplicate (external_source, external_id) check
    ext_source = rec.get("external_source")
    ext_id = rec.get("external_id")
    if ext_source is not None or ext_id is not None:
        if not (isinstance(ext_source, str) and ext_source.strip() and isinstance(ext_id, str) and ext_id.strip()):
            errors.append(f"{label}: external_source and external_id must both be non-empty when either is set")
        else:
            key = (ext_source.strip(), ext_id.strip())
            if key in seen_external_keys:
                errors.append(
                    f"{label}: duplicate (external_source, external_id)={key!r} (already used by {seen_external_keys[key]})"
                )
            else:
                seen_external_keys[key] = label

            if not skip_media_files:
                if dataset_root is None:
                    errors.append(f"{label}: dataset_root is required when media file verification is enabled")
                else:
                    image_rel, gif_rel = resolve_dataset_media_relpaths(rec)
                    if _resolve_existing_media_file(dataset_root, image_rel) is None:
                        errors.append(f"{label}: missing image file {image_rel!r} under {dataset_root}")
                    if _resolve_existing_media_file(dataset_root, gif_rel) is None:
                        errors.append(f"{label}: missing gif file {gif_rel!r} under {dataset_root}")


def render_validation_report_markdown(
    artifact: dict[str, Any],
    result: ValidationResult,
) -> str:
    """Render a human-readable markdown validation and merge review report."""
    lines: list[str] = [
        "# Exercises Catalog Validation & Merge Review Report",
        "",
        f"- **Status:** {'PASS' if result.ok else 'FAIL'}",
        f"- **Schema Version:** `{artifact.get('schema_version', 'unknown')}`",
        f"- **Dataset Commit:** `{artifact.get('dataset_commit', 'unknown')}`",
        f"- **Core Exercises:** {result.stats.get('core_count', 0)}",
        f"- **Matched Core Exercises:** {result.stats.get('matched_core_count', 0)}",
        f"- **Extended Exercises:** {result.stats.get('extended_count', 0)}",
        f"- **Cardio Exercises:** {result.stats.get('cardio_count', 0)}",
        f"- **Calendar Plan IDs Verified:** {result.stats.get('calendar_plan_ids_checked', 0)}",
        f"- **Validation Errors:** {len(result.errors)}",
        "",
    ]

    if result.errors:
        lines.append("## Validation Errors")
        lines.append("")
        for err in result.errors:
            lines.append(f"- {err}")
        lines.append("")

    merge_decisions = artifact.get("merge_decisions") or []
    lines.append("## Merge Decisions")
    lines.append("")
    if not merge_decisions:
        lines.append("_No merge decisions recorded._")
    else:
        lines.append("| External ID | Dataset Name | Match Status | Decision | Core ID | Core Name | Rationale |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for md in merge_decisions:
            lines.append(
                f"| `{md.get('external_id', '')}` | {md.get('dataset_name', '')} | "
                f"`{md.get('match_status', '')}` | `{md.get('decision', '')}` | "
                f"{md.get('merged_core_id', '') or '-'} | {md.get('merged_core_name', '') or '-'} | "
                f"{md.get('rationale', '')} |"
            )
    lines.append("")
    return "\n".join(lines)


def write_validation_report(
    report_path: Path,
    artifact: dict[str, Any],
    result: ValidationResult,
) -> None:
    """Write validation & merge review report as JSON (.json) or Markdown (default)."""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    if report_path.suffix.lower() == ".json":
        payload = {
            "ok": result.ok,
            "stats": result.stats,
            "errors": result.errors,
            "warnings": result.warnings,
            "merge_decisions": artifact.get("merge_decisions") or [],
        }
        report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        report_path.write_text(render_validation_report_markdown(artifact, result), encoding="utf-8")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Zero-trust validator for the enriched exercises catalog artifact.")
    parser.add_argument("--artifact", type=Path, required=True, help="Path to enriched catalog artifact JSON")
    parser.add_argument(
        "--core-snapshot",
        type=Path,
        default=None,
        help="Optional path to core snapshot JSON (defaults to services/principles.md + services/exersices*.json)",
    )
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
        help="Path to services/exercises-service/exercises_service/muscle_metadata.json",
    )
    parser.add_argument(
        "--dataset-root",
        type=Path,
        default=DEFAULT_DATASET_ROOT,
        help="Root directory of exercises-dataset containing images/*.jpg and videos/*.gif",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="Optional output path for merge review report (.md or .json)",
    )
    parser.add_argument(
        "--skip-media-files",
        action="store_true",
        help="Skip verifying physical .jpg and .gif files on disk (for CI/unit tests without raw media dir)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    artifact = json.loads(args.artifact.read_text(encoding="utf-8"))
    core_snapshot = load_core_snapshot(args.core_snapshot)
    calendar_plan_ids = extract_calendar_plan_exercise_ids(args.calendar_plans)
    valid_muscle_keys = load_muscle_keys(args.muscle_metadata)
    valid_muscle_groups = load_valid_muscle_groups(args.muscle_metadata)

    result = validate_catalog_artifact(
        artifact,
        core_snapshot=core_snapshot,
        calendar_plan_ids=calendar_plan_ids,
        valid_muscle_keys=valid_muscle_keys,
        valid_muscle_groups=valid_muscle_groups,
        dataset_root=args.dataset_root,
        skip_media_files=args.skip_media_files,
    )

    if args.report is not None:
        write_validation_report(args.report, artifact, result)

    if not result.ok:
        print(f"VALIDATION FAILED with {len(result.errors)} error(s):")
        for err in result.errors:
            print(f"  - {err}")
        return 1

    print(
        f"VALIDATION PASSED (core={result.stats['core_count']}, "
        f"extended={result.stats['extended_count']}, "
        f"cardio={result.stats['cardio_count']}, "
        f"calendar_plan_ids={result.stats['calendar_plan_ids_checked']})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
