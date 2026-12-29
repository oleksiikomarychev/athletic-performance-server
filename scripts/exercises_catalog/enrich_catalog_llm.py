"""Step 6.2: Offline batched LLM enrichment for exercises catalog with JSONL checkpoint/resume."""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, Field

from .taxonomy import (
    CANONICAL_CORE_FIELDS,
    DEFAULT_ATTRIBUTION,
    DEFAULT_EXTERNAL_SOURCE,
    DEFAULT_MUSCLE_METADATA_PATH,
    load_core_snapshot,
    load_muscle_keys,
)

TModel = TypeVar("TModel", bound=BaseModel)
LLMCaller = Callable[[str, type[TModel]], TModel | dict[str, Any] | Awaitable[TModel | dict[str, Any]]]


class ExtendedEnrichmentItem(BaseModel):
    """Structured LLM enrichment output for a single prepared dataset exercise."""

    external_id: str
    merge_decision: Literal["merge", "reject", "new"]
    merge_core_id: int | None = None
    merge_rationale: str = ""
    target_muscles: list[str] = Field(default_factory=list)
    synergist_muscles: list[str] = Field(default_factory=list)
    movement_type: Literal["compound", "isolation"]
    region: Literal["upper", "lower"] | None = None
    root_exercise_id: int | None = None
    name_en: str
    name_uk: str
    instructions_en: str
    instructions_uk: str
    instruction_steps_en: list[str]
    instruction_steps_uk: list[str]


class ExtendedEnrichmentBatchResponse(BaseModel):
    """Batched structured output for prepared dataset exercises."""

    items: list[ExtendedEnrichmentItem]


class CoreEnrichmentItem(BaseModel):
    """Structured LLM localization output for an existing core exercise (canonical fields immutable)."""

    core_id: int
    name_en: str
    name_uk: str
    instructions_en: str
    instructions_uk: str
    instruction_steps_en: list[str]
    instruction_steps_uk: list[str]
    aliases: list[str] = Field(default_factory=list)


class CoreEnrichmentBatchResponse(BaseModel):
    """Batched structured output for existing core exercises."""

    items: list[CoreEnrichmentItem]


class GeminiStructuredClient:
    """Wrapper over google-genai Client returning validated Pydantic structured output."""

    def __init__(
        self,
        *,
        model: str = "gemini-2.5-flash",
        api_key: str | None = None,
        temperature: float = 0.1,
    ) -> None:
        from google import genai
        from google.genai import types

        self._types = types
        resolved_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self._client = genai.Client(api_key=resolved_key) if resolved_key else genai.Client()
        self.model = model
        self.temperature = temperature

    async def __call__(self, prompt: str, response_schema: type[TModel]) -> TModel:
        def _invoke() -> TModel:
            config = self._types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=response_schema,
                temperature=self.temperature,
            )
            response = self._client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=config,
            )
            parsed = getattr(response, "parsed", None)
            if isinstance(parsed, response_schema):
                return parsed
            raw_text = getattr(response, "text", None) or ""
            return response_schema.model_validate_json(raw_text)

        return await asyncio.to_thread(_invoke)


def _chunk_list(items: list[Any], batch_size: int) -> list[list[Any]]:
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    return [items[i : i + batch_size] for i in range(0, len(items), batch_size)]


def build_extended_batch_prompt(
    batch: list[dict[str, Any]],
    *,
    valid_muscle_keys: list[str],
    core_roots: dict[int, str],
) -> str:
    """Build strict structured prompt for enriching a batch of prepared dataset exercises."""
    compact_batch = [
        {
            "external_id": rec["external_id"],
            "name": rec["name"],
            "aliases": rec.get("aliases") or [],
            "equipment": rec["equipment"],
            "equipment_detail": rec["equipment_detail"],
            "muscle_group": rec["muscle_group"],
            "default_target_muscles": rec.get("default_target_muscles") or [],
            "default_synergist_muscles": rec.get("default_synergist_muscles") or [],
            "default_region": rec.get("region"),
            "instructions_en": rec.get("instructions_en") or "",
            "instruction_steps_en": rec.get("instruction_steps_en") or [],
            "match_status": rec.get("match_status"),
            "matched_core_id": rec.get("matched_core_id"),
            "match_candidates": rec.get("match_candidates") or [],
        }
        for rec in batch
    ]
    roots_listing = ", ".join(f"{cid}: {cname}" for cid, cname in sorted(core_roots.items()))
    return (
        "You are an expert strength & conditioning coach and Ukrainian/English translator.\n"
        "Annotate and translate each exercise below into natural English (en) and Ukrainian (uk).\n\n"
        "STRICT RULES:\n"
        "1. Muscle keys MUST ONLY come from this exact 55-key taxonomy:\n"
        f"   {json.dumps(valid_muscle_keys)}\n"
        "2. For muscle_group == 'Cardio': target_muscles MUST be [], synergist_muscles MUST be [], region MUST be null.\n"
        "3. For non-Cardio exercises: target_muscles MUST be non-empty valid keys from the 55-key list.\n"
        "4. movement_type MUST be 'compound' or 'isolation'. region MUST be 'upper', 'lower', or null (for Cardio/Core).\n"
        "5. root_exercise_id MUST be null OR an integer ID from this exact core catalog map:\n"
        f"   {{{roots_listing}}}\n"
        "6. Merge evaluation:\n"
        "   - If match_status == 'exact_match', confirm merge_decision='merge' and merge_core_id=matched_core_id "
        "unless clearly a different movement.\n"
        "   - If match_status == 'candidate_merge', inspect match_candidates carefully. Set merge_decision='merge' "
        "and merge_core_id=<candidate core_id> ONLY if it is the exact same exercise and equipment; otherwise set "
        "merge_decision='reject' and merge_core_id=null, with a concise merge_rationale.\n"
        "   - If match_status == 'new_extended', set merge_decision='new' and merge_core_id=null.\n"
        "7. Provide natural, idiomatic Ukrainian (uk) and clean English (en) for name_en, name_uk, instructions_en, "
        "instructions_uk, instruction_steps_en (non-empty list), instruction_steps_uk (non-empty list).\n"
        "8. Return one item per input exercise preserving exact external_id.\n\n"
        f"INPUT EXERCISES:\n{json.dumps(compact_batch, ensure_ascii=False, indent=2)}\n"
    )


def build_core_batch_prompt(
    batch: list[dict[str, Any]],
    *,
    matched_dataset_by_core: dict[int, dict[str, Any]],
) -> str:
    """Build strict structured prompt for localizing existing core exercises without mutating canonical fields."""
    compact_batch = []
    for core_rec in batch:
        cid = int(core_rec["id"])
        ds_match = matched_dataset_by_core.get(cid)
        compact_batch.append(
            {
                "core_id": cid,
                "canonical_name": core_rec["name"],
                "muscle_group": core_rec.get("muscle_group"),
                "equipment": core_rec.get("equipment"),
                "movement_type": core_rec.get("movement_type"),
                "matched_dataset_instructions_en": (ds_match or {}).get("instructions_en", ""),
                "matched_dataset_steps_en": (ds_match or {}).get("instruction_steps_en", []),
                "matched_dataset_aliases": (ds_match or {}).get("aliases", []),
            }
        )
    return (
        "You are an expert strength & conditioning coach and Ukrainian/English translator.\n"
        "For each existing CORE exercise below, provide natural English (en) and Ukrainian (uk) localization:\n"
        "- name_en (keep faithful to canonical_name), name_uk (idiomatic Ukrainian gym terminology)\n"
        "- instructions_en & instructions_uk (concise, actionable form guidance; reuse/refine matched_dataset_instructions_en when available)\n"
        "- instruction_steps_en & instruction_steps_uk (non-empty ordered step lists)\n"
        "- aliases (useful search synonyms in EN/UK; preserve any matched_dataset_aliases)\n"
        "Do NOT alter canonical IDs or metadata. Return one item per input core_id.\n\n"
        f"CORE EXERCISES:\n{json.dumps(compact_batch, ensure_ascii=False, indent=2)}\n"
    )


def load_checkpoint(checkpoint_path: Path | None) -> dict[str, list[dict[str, Any]]]:
    """Read completed batch results from a JSONL checkpoint file."""
    completed: dict[str, list[dict[str, Any]]] = {}
    if checkpoint_path is None or not checkpoint_path.exists():
        return completed
    for line in checkpoint_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        batch_key = payload.get("batch_key")
        items = payload.get("items")
        if isinstance(batch_key, str) and isinstance(items, list):
            completed[batch_key] = items
    return completed


def _append_checkpoint_record(checkpoint_path: Path | None, record: dict[str, Any]) -> None:
    if checkpoint_path is None:
        return
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    with checkpoint_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()


async def _invoke_caller[T: BaseModel](
    caller: LLMCaller[T],
    prompt: str,
    schema_cls: type[T],
) -> T:
    result = caller(prompt, schema_cls)
    if inspect.isawaitable(result):
        result = await result
    if isinstance(result, schema_cls):
        return result
    if isinstance(result, BaseModel):
        return schema_cls.model_validate(result.model_dump())
    return schema_cls.model_validate(result)


def _dedup_strings(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for val in values:
        trimmed = " ".join(str(val).strip().split())
        if trimmed and trimmed.lower() not in seen:
            seen.add(trimmed.lower())
            out.append(trimmed)
    return out


async def enrich_catalog(
    prepared_payload: dict[str, Any],
    core_snapshot: dict[int, dict[str, Any]],
    *,
    llm_caller: LLMCaller[Any] | None = None,
    checkpoint_path: Path | None = None,
    muscle_metadata_path: Path = DEFAULT_MUSCLE_METADATA_PATH,
    model: str = "gemini-2.5-flash",
    batch_size: int = 25,
    concurrency: int = 3,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run batched LLM enrichment with checkpoint/resume and assemble the catalog artifact."""
    valid_muscle_keys = sorted(load_muscle_keys(muscle_metadata_path))
    valid_muscle_set = set(valid_muscle_keys)
    core_roots = {int(cid): str(rec["name"]) for cid, rec in core_snapshot.items()}

    prepared_records: list[dict[str, Any]] = list(prepared_payload.get("records") or [])
    extended_batches = _chunk_list(prepared_records, batch_size)
    core_sorted = [core_snapshot[cid] for cid in sorted(core_snapshot.keys())]
    core_batches = _chunk_list(core_sorted, batch_size)

    completed = load_checkpoint(checkpoint_path)

    if dry_run:
        pending_ext = sum(1 for idx in range(len(extended_batches)) if f"extended:{idx}" not in completed)
        pending_core = sum(1 for idx in range(len(core_batches)) if f"core:{idx}" not in completed)
        return {
            "dry_run": True,
            "model": model,
            "extended_record_count": len(prepared_records),
            "core_record_count": len(core_sorted),
            "extended_batches_total": len(extended_batches),
            "extended_batches_pending": pending_ext,
            "core_batches_total": len(core_batches),
            "core_batches_pending": pending_core,
            "checkpoint_batches_loaded": len(completed),
        }

    caller = llm_caller or GeminiStructuredClient(model=model)
    semaphore = asyncio.Semaphore(max(1, concurrency))
    checkpoint_lock = asyncio.Lock()

    async def _run_extended_batch(batch_idx: int, batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        batch_key = f"extended:{batch_idx}"
        if batch_key in completed:
            return completed[batch_key]
        prompt = build_extended_batch_prompt(
            batch,
            valid_muscle_keys=valid_muscle_keys,
            core_roots=core_roots,
        )
        async with semaphore:
            response = await _invoke_caller(caller, prompt, ExtendedEnrichmentBatchResponse)
        dumped_items = [item.model_dump() for item in response.items]
        async with checkpoint_lock:
            _append_checkpoint_record(
                checkpoint_path,
                {
                    "batch_key": batch_key,
                    "kind": "extended",
                    "external_ids": [r["external_id"] for r in batch],
                    "items": dumped_items,
                },
            )
            completed[batch_key] = dumped_items
        return dumped_items

    extended_batch_results = await asyncio.gather(
        *(_run_extended_batch(idx, batch) for idx, batch in enumerate(extended_batches))
    )

    llm_ext_by_id: dict[str, dict[str, Any]] = {}
    for batch_items in extended_batch_results:
        for item in batch_items:
            llm_ext_by_id[str(item["external_id"])] = item

    # Resolve merges against core (guarding against duplicate merges onto the same core_id)
    matched_dataset_by_core: dict[int, dict[str, Any]] = {}
    merge_decisions: list[dict[str, Any]] = []
    extended_exercises: list[dict[str, Any]] = []

    external_source = str(prepared_payload.get("external_source") or DEFAULT_EXTERNAL_SOURCE)

    for rec in prepared_records:
        ext_id = str(rec["external_id"])
        llm_item = llm_ext_by_id.get(ext_id)
        if llm_item is None:
            raise ValueError(f"LLM enrichment response missing external_id={ext_id!r}")

        match_status = rec.get("match_status", "new_extended")
        candidate_ids = [int(c["core_id"]) for c in (rec.get("match_candidates") or [])]

        decision = llm_item.get("merge_decision", "new")
        merge_core_id = llm_item.get("merge_core_id")
        rationale = str(llm_item.get("merge_rationale") or "").strip()

        if decision == "merge" and merge_core_id is not None and int(merge_core_id) in core_snapshot:
            target_core_id = int(merge_core_id)
            if target_core_id not in matched_dataset_by_core:
                matched_dataset_by_core[target_core_id] = {
                    **rec,
                    "llm_enrichment": llm_item,
                }
                merge_decisions.append(
                    {
                        "external_id": ext_id,
                        "dataset_name": rec["name"],
                        "match_status": match_status,
                        "candidate_core_ids": candidate_ids,
                        "decision": "merged",
                        "merged_core_id": target_core_id,
                        "merged_core_name": core_snapshot[target_core_id]["name"],
                        "rationale": rationale or "Confirmed equivalent core exercise",
                    }
                )
                continue
            # Collision: another dataset entry already claimed this core_id
            merge_decisions.append(
                {
                    "external_id": ext_id,
                    "dataset_name": rec["name"],
                    "match_status": match_status,
                    "candidate_core_ids": candidate_ids,
                    "decision": "rejected_collision",
                    "merged_core_id": None,
                    "merged_core_name": None,
                    "rationale": (
                        f"Core ID {target_core_id} already matched by external_id="
                        f"{matched_dataset_by_core[target_core_id]['external_id']}; kept as extended."
                    ),
                }
            )
        elif match_status in ("exact_match", "candidate_merge"):
            merge_decisions.append(
                {
                    "external_id": ext_id,
                    "dataset_name": rec["name"],
                    "match_status": match_status,
                    "candidate_core_ids": candidate_ids,
                    "decision": "rejected",
                    "merged_core_id": None,
                    "merged_core_name": None,
                    "rationale": rationale or "Rejected merge candidate; kept as extended exercise",
                }
            )

        muscle_group = rec["muscle_group"]
        if muscle_group == "Cardio":
            target_muscles: list[str] = []
            synergist_muscles: list[str] = []
            region: str | None = None
        else:
            raw_targets = [m for m in (llm_item.get("target_muscles") or []) if m in valid_muscle_set]
            target_muscles = raw_targets or list(rec.get("default_target_muscles") or [])
            target_set = set(target_muscles)
            raw_synergists = [
                m for m in (llm_item.get("synergist_muscles") or []) if m in valid_muscle_set and m not in target_set
            ]
            synergist_muscles = raw_synergists
            region = llm_item.get("region")
            if region not in ("upper", "lower", None):
                region = rec.get("region")

        raw_root = llm_item.get("root_exercise_id")
        root_exercise_id = int(raw_root) if raw_root is not None and int(raw_root) in core_snapshot else None

        name_en = str(llm_item.get("name_en") or rec["name"]).strip()
        name_uk = str(llm_item.get("name_uk") or "").strip()
        instructions_en = str(llm_item.get("instructions_en") or rec.get("instructions_en") or "").strip()
        instructions_uk = str(llm_item.get("instructions_uk") or "").strip()
        steps_en = [str(s).strip() for s in (llm_item.get("instruction_steps_en") or []) if str(s).strip()]
        steps_uk = [str(s).strip() for s in (llm_item.get("instruction_steps_uk") or []) if str(s).strip()]

        extended_exercises.append(
            {
                "name": name_en,
                "muscle_group": muscle_group,
                "equipment": rec["equipment"],
                "equipment_detail": rec["equipment_detail"],
                "target_muscles": target_muscles,
                "synergist_muscles": synergist_muscles,
                "movement_type": llm_item["movement_type"],
                "region": region,
                "root_exercise_id": root_exercise_id,
                "external_source": rec.get("external_source") or external_source,
                "external_id": ext_id,
                "media_id": rec.get("media_id"),
                "source_image_path": rec.get("source_image_path"),
                "source_gif_path": rec.get("source_gif_path"),
                "attribution": rec.get("attribution") or DEFAULT_ATTRIBUTION,
                "catalog_tier": "extended",
                "name_i18n": {"en": name_en, "uk": name_uk},
                "aliases": _dedup_strings(list(rec.get("aliases") or [])),
                "instructions": {"en": instructions_en, "uk": instructions_uk},
                "instruction_steps": {"en": steps_en, "uk": steps_uk},
            }
        )

    # Enrich all core exercises (EN/UK localization & instructions ONLY — canonical fields strictly immutable!)
    async def _run_core_batch(batch_idx: int, batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        batch_key = f"core:{batch_idx}"
        if batch_key in completed:
            return completed[batch_key]
        prompt = build_core_batch_prompt(batch, matched_dataset_by_core=matched_dataset_by_core)
        async with semaphore:
            response = await _invoke_caller(caller, prompt, CoreEnrichmentBatchResponse)
        dumped_items = [item.model_dump() for item in response.items]
        async with checkpoint_lock:
            _append_checkpoint_record(
                checkpoint_path,
                {
                    "batch_key": batch_key,
                    "kind": "core",
                    "core_ids": [int(c["id"]) for c in batch],
                    "items": dumped_items,
                },
            )
            completed[batch_key] = dumped_items
        return dumped_items

    core_batch_results = await asyncio.gather(*(_run_core_batch(idx, batch) for idx, batch in enumerate(core_batches)))

    llm_core_by_id: dict[int, dict[str, Any]] = {}
    for batch_items in core_batch_results:
        for item in batch_items:
            llm_core_by_id[int(item["core_id"])] = item

    core_enrichments: list[dict[str, Any]] = []
    for core_rec in core_sorted:
        cid = int(core_rec["id"])
        llm_core = llm_core_by_id.get(cid)
        if llm_core is None:
            raise ValueError(f"LLM core enrichment response missing core_id={cid}")

        matched_ds = matched_dataset_by_core.get(cid)
        combined_aliases = list(llm_core.get("aliases") or [])
        if matched_ds:
            combined_aliases.extend(matched_ds.get("aliases") or [])

        # Strictly copy ALL canonical core fields verbatim from core_snapshot.
        enriched_core: dict[str, Any] = {
            field: (list(core_rec[field]) if isinstance(core_rec.get(field), list) else core_rec.get(field))
            for field in CANONICAL_CORE_FIELDS
        }
        enriched_core.update(
            {
                "catalog_tier": "core",
                "equipment_detail": matched_ds["equipment_detail"] if matched_ds else None,
                "external_source": (matched_ds.get("external_source") or external_source) if matched_ds else None,
                "external_id": str(matched_ds["external_id"]) if matched_ds else None,
                "media_id": matched_ds.get("media_id") if matched_ds else None,
                "source_image_path": matched_ds.get("source_image_path") if matched_ds else None,
                "source_gif_path": matched_ds.get("source_gif_path") if matched_ds else None,
                "attribution": (matched_ds.get("attribution") or DEFAULT_ATTRIBUTION) if matched_ds else None,
                "name_i18n": {
                    "en": str(llm_core.get("name_en") or core_rec["name"]).strip(),
                    "uk": str(llm_core.get("name_uk") or "").strip(),
                },
                "aliases": _dedup_strings(combined_aliases),
                "instructions": {
                    "en": str(llm_core.get("instructions_en") or "").strip(),
                    "uk": str(llm_core.get("instructions_uk") or "").strip(),
                },
                "instruction_steps": {
                    "en": [str(s).strip() for s in (llm_core.get("instruction_steps_en") or []) if str(s).strip()],
                    "uk": [str(s).strip() for s in (llm_core.get("instruction_steps_uk") or []) if str(s).strip()],
                },
            }
        )
        core_enrichments.append(enriched_core)

    return {
        "schema_version": "1.0",
        "external_source": external_source,
        "dataset_commit": str(prepared_payload.get("dataset_commit") or "unknown"),
        "generated_at": datetime.now(UTC).isoformat(),
        "model": model,
        "core_enrichments": core_enrichments,
        "extended_exercises": extended_exercises,
        "merge_decisions": merge_decisions,
    }


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Enrich prepared exercises dataset and core catalog using Gemini structured output."
    )
    parser.add_argument("--prepared", type=Path, required=True, help="Path to prepared dataset JSON")
    parser.add_argument(
        "--core-snapshot",
        type=Path,
        default=None,
        help="Optional path to core snapshot JSON (defaults to services/principles.md + services/exersices*.json)",
    )
    parser.add_argument("--output", type=Path, required=True, help="Output path for enriched catalog artifact JSON")
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=None,
        help="Path to JSONL checkpoint file for resume support",
    )
    parser.add_argument(
        "--model",
        type=str,
        default="gemini-2.5-flash",
        help="Gemini model name (default: gemini-2.5-flash)",
    )
    parser.add_argument("--batch-size", type=int, default=25, help="Batch size per LLM request (default: 25)")
    parser.add_argument("--concurrency", type=int, default=3, help="Max concurrent LLM batch calls (default: 3)")
    parser.add_argument(
        "--muscle-metadata",
        type=Path,
        default=DEFAULT_MUSCLE_METADATA_PATH,
        help="Path to muscle_metadata.json",
    )
    parser.add_argument("--dry-run", action="store_true", help="Report planned batches without calling LLM")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    prepared_payload = json.loads(args.prepared.read_text(encoding="utf-8"))
    core_snapshot = load_core_snapshot(args.core_snapshot)

    result = asyncio.run(
        enrich_catalog(
            prepared_payload,
            core_snapshot,
            checkpoint_path=args.checkpoint,
            muscle_metadata_path=args.muscle_metadata,
            model=args.model,
            batch_size=args.batch_size,
            concurrency=args.concurrency,
            dry_run=args.dry_run,
        )
    )

    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"Enriched catalog artifact written to {args.output} "
        f"(core={len(result['core_enrichments'])}, extended={len(result['extended_exercises'])}, "
        f"merge_decisions={len(result['merge_decisions'])})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
