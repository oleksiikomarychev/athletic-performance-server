"""Step 6.1: Deterministically prepare, deduplicate, clean, and match exercises-dataset against core catalog."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .taxonomy import (
    DEFAULT_ATTRIBUTION,
    DEFAULT_DATASET_ROOT,
    DEFAULT_EXTERNAL_SOURCE,
    clean_exercise_name,
    load_core_snapshot,
    map_category_target,
    map_secondary_muscles,
    normalize_dedup_key,
    normalize_equipment,
    resolve_dataset_media_relpaths,
    strip_gender_suffix,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOP_WORDS: frozenset[str] = frozenset(
    {"a", "an", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"}
)
_TOKEN_SYNONYMS: dict[str, str] = {
    "dumbbells": "dumbbell",
    "bicep": "biceps",
    "tricep": "triceps",
    "raises": "raise",
    "curls": "curl",
    "presses": "press",
    "extensions": "extension",
    "pulldowns": "pulldown",
    "rows": "row",
    "squats": "squat",
    "lunges": "lunge",
    "crunches": "crunch",
    "dips": "dip",
    "pushups": "pushup",
    "pullups": "pullup",
    "chinups": "chinup",
    "flies": "fly",
    "flyes": "fly",
    "flys": "fly",
    "shrugs": "shrug",
    "delts": "delt",
    "abs": "ab",
    "calves": "calf",
    "lever": "machine",
    "leverage": "machine",
}


def _singularize_token(token: str) -> str:
    if token in _TOKEN_SYNONYMS:
        return _TOKEN_SYNONYMS[token]
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("s") and not token.endswith(("ss", "us", "is", "eps")):
        return token[:-1]
    return token


def normalize_match_tokens(name: str) -> list[str]:
    """Tokenize and lightly canonicalize an exercise name for similarity matching."""
    stripped = strip_gender_suffix(name).lower()
    raw_tokens = _TOKEN_RE.findall(stripped)
    tokens: list[str] = []
    for tok in raw_tokens:
        if tok in _STOP_WORDS:
            continue
        tokens.append(_singularize_token(tok))
    return tokens


def normalize_exact_key(name: str) -> str:
    """Return punctuation-insensitive normalized string for exact matching."""
    return " ".join(normalize_match_tokens(name))


def compute_name_similarity(
    dataset_name: str,
    core_name: str,
    *,
    same_equipment: bool,
    same_muscle_group: bool,
) -> float:
    """Compute token Jaccard similarity with small deterministic tie-break boosts."""
    ds_tokens = set(normalize_match_tokens(dataset_name))
    core_tokens = set(normalize_match_tokens(core_name))
    if not ds_tokens or not core_tokens:
        return 0.0
    intersection = len(ds_tokens & core_tokens)
    union = len(ds_tokens | core_tokens)
    jaccard = intersection / union
    score = jaccard
    if same_equipment:
        score += 0.06
    if same_muscle_group:
        score += 0.04
    return round(min(score, 1.0), 4)


def _extract_english_instructions(record: dict[str, Any]) -> tuple[str, list[str]]:
    raw_instr = record.get("instructions")
    if isinstance(raw_instr, dict):
        instr_en = str(raw_instr.get("en") or "").strip()
    elif isinstance(raw_instr, str):
        instr_en = raw_instr.strip()
    else:
        instr_en = ""

    raw_steps = record.get("instruction_steps")
    steps_en: list[str] = []
    if isinstance(raw_steps, dict):
        candidates = raw_steps.get("en") or []
    elif isinstance(raw_steps, list):
        candidates = raw_steps
    else:
        candidates = []
    for step in candidates:
        text = str(step).strip()
        if text:
            steps_en.append(text)

    if not instr_en and steps_en:
        instr_en = " ".join(steps_en)
    if not steps_en and instr_en:
        steps_en = [s.strip() for s in re.split(r"(?<=[.!?])\s+", instr_en) if s.strip()]

    return instr_en, steps_en


def _select_primary_record(group: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministically choose the primary record from an internal duplicate group."""

    def _sort_key(rec: dict[str, Any]) -> tuple[int, int, int, str]:
        raw_name = str(rec.get("name") or "")
        has_gender = 1 if ("(male)" in raw_name.lower() or "(female)" in raw_name.lower()) else 0
        has_media = 0 if (rec.get("image") and rec.get("gif_url")) else 1
        rec_id = str(rec.get("id") or "")
        numeric_id = int(rec_id) if rec_id.isdigit() else 999_999_999
        return (has_gender, has_media, numeric_id, rec_id)

    return sorted(group, key=_sort_key)[0]


def _detect_git_commit(dataset_path: Path) -> str:
    repo_dir = dataset_path.parent
    if repo_dir.name == "data":
        repo_dir = repo_dir.parent
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_dir), "rev-parse", "--short", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def prepare_dataset(
    dataset_records: list[dict[str, Any]],
    core_snapshot: dict[int, dict[str, Any]],
    *,
    dataset_commit: str = "unknown",
    candidate_threshold: float = 0.55,
    max_candidates: int = 3,
    external_source: str = DEFAULT_EXTERNAL_SOURCE,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Deduplicate, normalize, map taxonomy, and find core merge candidates."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in dataset_records:
        dedup_key = normalize_dedup_key(str(rec.get("name") or ""))
        grouped[dedup_key].append(rec)

    dedup_entries: list[dict[str, Any]] = []
    prepared_records: list[dict[str, Any]] = []

    core_by_exact_key: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for core_rec in core_snapshot.values():
        core_by_exact_key[normalize_exact_key(core_rec["name"])].append(core_rec)

    for dedup_key in sorted(grouped.keys()):
        group = grouped[dedup_key]
        primary = _select_primary_record(group)
        dropped = [r for r in group if str(r.get("id")) != str(primary.get("id"))]

        if dropped:
            dedup_entries.append(
                {
                    "normalized_key": dedup_key,
                    "primary_external_id": str(primary["id"]),
                    "primary_name": str(primary["name"]),
                    "dropped_external_ids": [str(r["id"]) for r in dropped],
                    "dropped_names": [str(r["name"]) for r in dropped],
                }
            )

        clean_name, base_aliases = clean_exercise_name(str(primary["name"]))
        aliases: list[str] = []
        seen_alias: set[str] = set()
        raw_aliases = [*base_aliases, *(str(dup.get("name") or "") for dup in dropped)]
        for alias in raw_aliases:
            trimmed = " ".join(alias.strip().split())
            if trimmed and trimmed not in seen_alias:
                seen_alias.add(trimmed)
                aliases.append(trimmed)

        canonical_eq, equipment_detail = normalize_equipment(str(primary.get("equipment") or ""))
        cat_mapped = map_category_target(
            str(primary.get("category") or ""),
            str(primary.get("target") or ""),
        )
        muscle_group = cat_mapped["muscle_group"]
        default_targets = list(cat_mapped["target_muscles"])
        region = cat_mapped["region"]

        if muscle_group == "Cardio":
            default_targets = []
            default_synergists: list[str] = []
            region = None
        else:
            default_synergists = map_secondary_muscles(
                primary.get("secondary_muscles") or primary.get("secondaryMuscles"),
                exclude=default_targets,
            )

        instr_en, steps_en = _extract_english_instructions(primary)
        source_image_path, source_gif_path = resolve_dataset_media_relpaths(primary)

        # Match against core exercises
        exact_key = normalize_exact_key(clean_name)
        exact_core_matches = core_by_exact_key.get(exact_key, [])
        matched_core_id: int | None = None
        match_status = "new_extended"
        candidates: list[dict[str, Any]] = []

        if exact_core_matches:
            # Prefer same equipment if multiple core entries share normalized key
            exact_sorted = sorted(
                exact_core_matches,
                key=lambda c: (0 if c.get("equipment") == canonical_eq else 1, c["id"]),
            )
            chosen = exact_sorted[0]
            same_eq = chosen.get("equipment") == canonical_eq
            same_mg = chosen.get("muscle_group") == muscle_group
            candidates = [
                {
                    "core_id": c["id"],
                    "core_name": c["name"],
                    "score": 1.0,
                    "same_equipment": c.get("equipment") == canonical_eq,
                    "same_muscle_group": c.get("muscle_group") == muscle_group,
                }
                for c in exact_sorted[:max_candidates]
            ]
            if same_eq or len(exact_sorted) == 1:
                matched_core_id = chosen["id"]
                match_status = "exact_match"
            else:
                match_status = "candidate_merge"
        else:
            scored: list[dict[str, Any]] = []
            for core_rec in core_snapshot.values():
                same_eq = core_rec.get("equipment") == canonical_eq
                same_mg = core_rec.get("muscle_group") == muscle_group
                sim = compute_name_similarity(
                    clean_name,
                    core_rec["name"],
                    same_equipment=same_eq,
                    same_muscle_group=same_mg,
                )
                if sim >= candidate_threshold:
                    scored.append(
                        {
                            "core_id": core_rec["id"],
                            "core_name": core_rec["name"],
                            "score": sim,
                            "same_equipment": same_eq,
                            "same_muscle_group": same_mg,
                        }
                    )
            scored.sort(key=lambda item: (-item["score"], item["core_id"]))
            if scored:
                candidates = scored[:max_candidates]
                match_status = "candidate_merge"

        prepared_records.append(
            {
                "external_source": external_source,
                "external_id": str(primary["id"]),
                "media_id": primary.get("media_id"),
                "raw_name": str(primary["name"]),
                "name": clean_name,
                "aliases": aliases,
                "equipment": canonical_eq,
                "equipment_detail": equipment_detail,
                "raw_equipment": primary.get("equipment"),
                "category": primary.get("category"),
                "target": primary.get("target"),
                "muscle_group": muscle_group,
                "default_target_muscles": default_targets,
                "default_synergist_muscles": default_synergists,
                "region": region,
                "instructions_en": instr_en,
                "instruction_steps_en": steps_en,
                "image": primary.get("image"),
                "gif_url": primary.get("gif_url"),
                "source_image_path": source_image_path,
                "source_gif_path": source_gif_path,
                "attribution": DEFAULT_ATTRIBUTION,
                "match_status": match_status,
                "matched_core_id": matched_core_id,
                "match_candidates": candidates,
            }
        )

    prepared_records.sort(
        key=lambda item: (
            int(item["external_id"]) if item["external_id"].isdigit() else 999_999_999,
            item["external_id"],
        )
    )

    stats = {
        "input_count": len(dataset_records),
        "deduplicated_count": len(prepared_records),
        "dropped_duplicate_count": sum(len(d["dropped_external_ids"]) for d in dedup_entries),
        "exact_match_count": sum(1 for r in prepared_records if r["match_status"] == "exact_match"),
        "candidate_merge_count": sum(1 for r in prepared_records if r["match_status"] == "candidate_merge"),
        "new_extended_count": sum(1 for r in prepared_records if r["match_status"] == "new_extended"),
        "cardio_count": sum(1 for r in prepared_records if r["muscle_group"] == "Cardio"),
    }

    now_iso = datetime.now(UTC).isoformat()
    prepared_payload = {
        "schema_version": "1.0",
        "external_source": external_source,
        "dataset_commit": dataset_commit,
        "generated_at": now_iso,
        "stats": stats,
        "records": prepared_records,
    }
    dedup_manifest = {
        "schema_version": "1.0",
        "external_source": external_source,
        "dataset_commit": dataset_commit,
        "generated_at": now_iso,
        "duplicate_group_count": len(dedup_entries),
        "dropped_record_count": stats["dropped_duplicate_count"],
        "duplicates": dedup_entries,
    }
    return prepared_payload, dedup_manifest


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare exercises-dataset for offline LLM enrichment and core catalog matching."
    )
    parser.add_argument(
        "--dataset-json",
        type=Path,
        default=DEFAULT_DATASET_ROOT / "data" / "exercises.json",
        help="Path to exercises-dataset exercises.json",
    )
    parser.add_argument(
        "--core-snapshot",
        type=Path,
        default=None,
        help="Optional path to core snapshot JSON (defaults to services/principles.md + services/exersices*.json)",
    )
    parser.add_argument(
        "--output-prepared",
        type=Path,
        required=True,
        help="Output path for prepared dataset JSON",
    )
    parser.add_argument(
        "--output-dedup-manifest",
        type=Path,
        required=True,
        help="Output path for duplicate collapse manifest JSON",
    )
    parser.add_argument(
        "--dataset-commit",
        type=str,
        default=None,
        help="Optional dataset git commit hash override",
    )
    parser.add_argument(
        "--candidate-threshold",
        type=float,
        default=0.55,
        help="Minimum similarity score to flag a core merge candidate",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    dataset_records = json.loads(args.dataset_json.read_text(encoding="utf-8"))
    if not isinstance(dataset_records, list):
        raise ValueError(f"Expected JSON array in {args.dataset_json}")

    core_snapshot = load_core_snapshot(args.core_snapshot)
    dataset_commit = args.dataset_commit or _detect_git_commit(args.dataset_json)

    prepared_payload, dedup_manifest = prepare_dataset(
        dataset_records,
        core_snapshot,
        dataset_commit=dataset_commit,
        candidate_threshold=args.candidate_threshold,
    )

    args.output_prepared.parent.mkdir(parents=True, exist_ok=True)
    args.output_prepared.write_text(
        json.dumps(prepared_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    args.output_dedup_manifest.parent.mkdir(parents=True, exist_ok=True)
    args.output_dedup_manifest.write_text(
        json.dumps(dedup_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print(
        f"Prepared {prepared_payload['stats']['deduplicated_count']} exercises "
        f"(dropped {prepared_payload['stats']['dropped_duplicate_count']} dupes, "
        f"{prepared_payload['stats']['exact_match_count']} exact matches, "
        f"{prepared_payload['stats']['candidate_merge_count']} candidate merges)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
