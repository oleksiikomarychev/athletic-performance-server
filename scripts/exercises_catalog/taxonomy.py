"""Shared taxonomy constants, deterministic mappings, and loaders for the exercises catalog pipeline."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MUSCLE_METADATA_PATH = (
    REPO_ROOT / "services" / "exercises-service" / "exercises_service" / "muscle_metadata.json"
)
DEFAULT_CALENDAR_PLANS_PATH = REPO_ROOT / "services" / "calendar_plans.json"
DEFAULT_PRINCIPLES_PATH = REPO_ROOT / "services" / "principles.md"
DEFAULT_CORE_EXERCISES_JSON_PATHS: tuple[Path, ...] = (
    REPO_ROOT / "services" / "exersices.json",
    REPO_ROOT / "services" / "add_exersices.json",
)
DEFAULT_DATASET_ROOT = REPO_ROOT / "exercise_repo" / "exercises-dataset"

DEFAULT_EXTERNAL_SOURCE = "exercises-dataset"
DEFAULT_ATTRIBUTION = "© Gym visual — https://gymvisual.com/"

CANONICAL_EQUIPMENT: frozenset[str] = frozenset({"barbell", "dumbbells", "machine", "cable", "bodyweight"})
VALID_MOVEMENT_TYPES: frozenset[str] = frozenset({"compound", "isolation"})
VALID_REGIONS: frozenset[str] = frozenset({"upper", "lower"})
VALID_CATALOG_TIERS: frozenset[str] = frozenset({"core", "extended", "custom"})

CANONICAL_CORE_FIELDS: tuple[str, ...] = (
    "id",
    "name",
    "muscle_group",
    "equipment",
    "target_muscles",
    "synergist_muscles",
    "movement_type",
    "region",
    "root_exercise_id",
)

CORE_E2E_PLACEHOLDER_IDS: frozenset[int] = frozenset({75, 78, 85, 86, 87, 88, 89})

# All 28 dataset equipment strings -> (canonical_equipment, equipment_detail_snake_case)
EQUIPMENT_MAP: dict[str, tuple[str, str]] = {
    # barbell (4)
    "barbell": ("barbell", "barbell"),
    "ez barbell": ("barbell", "ez_barbell"),
    "olympic barbell": ("barbell", "olympic_barbell"),
    "trap bar": ("barbell", "trap_bar"),
    # dumbbells (2)
    "dumbbell": ("dumbbells", "dumbbell"),
    "kettlebell": ("dumbbells", "kettlebell"),
    # machine (9)
    "leverage machine": ("machine", "leverage_machine"),
    "smith machine": ("machine", "smith_machine"),
    "sled machine": ("machine", "sled_machine"),
    "assisted": ("machine", "assisted"),
    "elliptical machine": ("machine", "elliptical_machine"),
    "skierg machine": ("machine", "skierg_machine"),
    "stationary bike": ("machine", "stationary_bike"),
    "stepmill machine": ("machine", "stepmill_machine"),
    "upper body ergometer": ("machine", "upper_body_ergometer"),
    # cable (4)
    "cable": ("cable", "cable"),
    "band": ("cable", "band"),
    "resistance band": ("cable", "resistance_band"),
    "rope": ("cable", "rope"),
    # bodyweight (9)
    "body weight": ("bodyweight", "body_weight"),
    "weighted": ("bodyweight", "weighted"),
    "stability ball": ("bodyweight", "stability_ball"),
    "medicine ball": ("bodyweight", "medicine_ball"),
    "bosu ball": ("bodyweight", "bosu_ball"),
    "roller": ("bodyweight", "roller"),
    "wheel roller": ("bodyweight", "wheel_roller"),
    "tire": ("bodyweight", "tire"),
    "hammer": ("bodyweight", "hammer"),
}

# All 19 dataset (category, target) pairs -> muscle_group, default target_muscles, and region
CATEGORY_TARGET_TO_MUSCLE_GROUP: dict[tuple[str, str], dict[str, Any]] = {
    ("back", "lats"): {
        "muscle_group": "Lats",
        "target_muscles": ["LatissimusDorsi"],
        "region": "upper",
    },
    ("back", "spine"): {
        "muscle_group": "LowerBack",
        "target_muscles": ["ErectorSpinae"],
        "region": "lower",
    },
    ("back", "traps"): {
        "muscle_group": "Traps",
        "target_muscles": ["TrapeziusUpper", "TrapeziusMiddle"],
        "region": "upper",
    },
    ("back", "upper back"): {
        "muscle_group": "Rows",
        "target_muscles": ["RhomboidMajor", "TrapeziusMiddle"],
        "region": "upper",
    },
    ("cardio", "cardiovascular system"): {
        "muscle_group": "Cardio",
        "target_muscles": [],
        "region": None,
    },
    ("chest", "pectorals"): {
        "muscle_group": "Chest",
        "target_muscles": ["PectoralisMajor"],
        "region": "upper",
    },
    ("chest", "serratus anterior"): {
        "muscle_group": "Chest",
        "target_muscles": ["SerratusAnterior"],
        "region": "upper",
    },
    ("lower arms", "forearms"): {
        "muscle_group": "Forearms",
        "target_muscles": ["ForearmFlexors", "ForearmExtensors"],
        "region": "upper",
    },
    ("lower legs", "calves"): {
        "muscle_group": "Calves",
        "target_muscles": ["GastrocnemiusMedialHead", "GastrocnemiusLateralHead", "Soleus"],
        "region": "lower",
    },
    ("neck", "levator scapulae"): {
        "muscle_group": "Neck",
        "target_muscles": ["LevatorScapulae"],
        "region": "upper",
    },
    ("shoulders", "delts"): {
        "muscle_group": "Shoulders",
        "target_muscles": ["DeltoidAnterior", "DeltoidLateral"],
        "region": "upper",
    },
    ("upper arms", "biceps"): {
        "muscle_group": "Biceps",
        "target_muscles": ["BicepsBrachiiLongHead", "BicepsBrachiiShortHead"],
        "region": "upper",
    },
    ("upper arms", "triceps"): {
        "muscle_group": "Triceps",
        "target_muscles": ["TricepsLongHead", "TricepsLateralHead", "TricepsMedialHead"],
        "region": "upper",
    },
    ("upper legs", "abductors"): {
        "muscle_group": "Glutes",
        "target_muscles": ["GluteusMedius", "GluteusMinimus"],
        "region": "lower",
    },
    ("upper legs", "adductors"): {
        "muscle_group": "Legs",
        "target_muscles": ["AdductorLongus", "AdductorMagnus", "AdductorBrevis"],
        "region": "lower",
    },
    ("upper legs", "glutes"): {
        "muscle_group": "Glutes",
        "target_muscles": ["GluteusMaximus"],
        "region": "lower",
    },
    ("upper legs", "hamstrings"): {
        "muscle_group": "Hamstrings",
        "target_muscles": [
            "HamstringsBicepsFemoris",
            "HamstringsSemitendinosus",
            "HamstringsSemimembranosus",
        ],
        "region": "lower",
    },
    ("upper legs", "quads"): {
        "muscle_group": "Quads",
        "target_muscles": [
            "QuadricepsRectusFemoris",
            "QuadricepsVastusLateralis",
            "QuadricepsVastusMedialis",
            "QuadricepsVastusIntermedius",
        ],
        "region": "lower",
    },
    ("waist", "abs"): {
        "muscle_group": "Core",
        "target_muscles": ["RectusAbdominis"],
        "region": None,
    },
}

# All 40 dataset secondary_muscles strings -> valid keys from muscle_metadata.json
SECONDARY_MUSCLE_MAP: dict[str, list[str]] = {
    "abdominals": ["RectusAbdominis"],
    "ankle stabilizers": ["Soleus", "TibialisAnterior"],
    "ankles": ["Soleus", "TibialisAnterior"],
    "back": ["LatissimusDorsi", "RhomboidMajor"],
    "biceps": ["BicepsBrachiiLongHead", "BicepsBrachiiShortHead"],
    "brachialis": ["Brachialis"],
    "calves": ["GastrocnemiusMedialHead", "GastrocnemiusLateralHead", "Soleus"],
    "chest": ["PectoralisMajor"],
    "core": ["RectusAbdominis", "TransversusAbdominis"],
    "deltoids": ["DeltoidAnterior", "DeltoidLateral"],
    "feet": ["Soleus", "TibialisAnterior"],
    "forearms": ["ForearmFlexors", "ForearmExtensors"],
    "glutes": ["GluteusMaximus"],
    "grip muscles": ["ForearmFlexors"],
    "groin": ["AdductorLongus", "AdductorMagnus", "Gracilis"],
    "hamstrings": [
        "HamstringsBicepsFemoris",
        "HamstringsSemitendinosus",
        "HamstringsSemimembranosus",
    ],
    "hands": ["ForearmFlexors"],
    "hip flexors": ["QuadricepsRectusFemoris", "Sartorius", "TensorFasciaeLatae"],
    "inner thighs": ["AdductorLongus", "AdductorMagnus", "Gracilis"],
    "latissimus dorsi": ["LatissimusDorsi"],
    "lats": ["LatissimusDorsi"],
    "lower abs": ["RectusAbdominis", "TransversusAbdominis"],
    "lower back": ["ErectorSpinae"],
    "obliques": ["ExternalOblique", "InternalOblique"],
    "quadriceps": [
        "QuadricepsRectusFemoris",
        "QuadricepsVastusLateralis",
        "QuadricepsVastusMedialis",
    ],
    "rear deltoids": ["DeltoidPosterior"],
    "rhomboids": ["RhomboidMajor", "RhomboidMinor"],
    "rotator cuff": ["Infraspinatus", "Supraspinatus", "Subscapularis", "TeresMinor"],
    "shins": ["TibialisAnterior"],
    "shoulders": ["DeltoidAnterior", "DeltoidLateral"],
    "soleus": ["Soleus"],
    "sternocleidomastoid": ["Sternocleidomastoid"],
    "trapezius": ["TrapeziusUpper", "TrapeziusMiddle"],
    "traps": ["TrapeziusUpper", "TrapeziusMiddle"],
    "triceps": ["TricepsLongHead", "TricepsLateralHead", "TricepsMedialHead"],
    "upper back": ["RhomboidMajor", "TrapeziusMiddle"],
    "upper chest": ["PectoralisMajor"],
    "wrist extensors": ["ForearmExtensors"],
    "wrist flexors": ["ForearmFlexors"],
    "wrists": ["ForearmFlexors", "ForearmExtensors"],
}

_PRINCIPLES_LINE_RE = re.compile(r"^(\d+)\s*-\s*(.+)\s+\(([^,()]+),\s*([^()]+)\)\s*$")
_GENDER_SUFFIX_RE = re.compile(r"\s*\((?:male|female)\)\s*", flags=re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")

_UPPERCASE_ACRONYMS: dict[str, str] = {
    "ez": "EZ",
    "trx": "TRX",
    "ghr": "GHR",
    "rdl": "RDL",
    "svend": "Svend",
    "t-bar": "T-Bar",
    "v-up": "V-Up",
    "v-ups": "V-Ups",
    "l-sit": "L-Sit",
    "y-raise": "Y-Raise",
    "w-raise": "W-Raise",
    "skierg": "SkiErg",
    "bosu": "BOSU",
    "jm": "JM",
}
_MINOR_WORDS: frozenset[str] = frozenset(
    {"a", "an", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with"}
)


def load_muscle_metadata(path: Path = DEFAULT_MUSCLE_METADATA_PATH) -> dict[str, dict[str, str]]:
    """Load muscle_metadata.json mapping muscle key -> {label, group}."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected dict in muscle metadata file: {path}")
    return data


def load_muscle_keys(path: Path = DEFAULT_MUSCLE_METADATA_PATH) -> set[str]:
    """Return the exact set of valid muscle keys from muscle_metadata.json."""
    return set(load_muscle_metadata(path).keys())


def load_valid_muscle_groups(path: Path = DEFAULT_MUSCLE_METADATA_PATH) -> set[str]:
    """Return all valid muscle_group names (16 groups in muscle_metadata.json + 'Cardio')."""
    meta = load_muscle_metadata(path)
    groups = {entry["group"] for entry in meta.values() if isinstance(entry, dict) and entry.get("group")}
    groups.add("Cardio")
    return groups


def extract_calendar_plan_exercise_ids(path: Path = DEFAULT_CALENDAR_PLANS_PATH) -> set[int]:
    """Extract all referenced exercise_definition_id values from services/calendar_plans.json."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    plans = raw.get("plans", []) if isinstance(raw, dict) else raw
    ids: set[int] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "exercise_definition_id" and isinstance(value, int) and not isinstance(value, bool):
                    ids.add(value)
                elif key in ("primary_focus_lifts", "exercise_ids") and isinstance(value, list):
                    for item in value:
                        if isinstance(item, int) and not isinstance(item, bool):
                            ids.add(item)
                else:
                    _walk(value)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(plans)
    return ids


def load_core_snapshot(
    snapshot_path: Path | str | None = None,
    *,
    principles_path: Path = DEFAULT_PRINCIPLES_PATH,
    exercises_json_paths: Sequence[Path] = DEFAULT_CORE_EXERCISES_JSON_PATHS,
    include_placeholders: bool = False,
) -> dict[int, dict[str, Any]]:
    """Load canonical core exercise snapshot keyed by integer exercise ID.

    Supports loading from an explicit JSON snapshot file (list of dicts,
    ``{"exercises": [...]}`` dict, or ``{"15": {...}}`` dict) OR reconstructing
    the baseline from ``services/principles.md`` + ``services/exersices.json`` +
    ``services/add_exersices.json``.
    """
    if snapshot_path is not None:
        resolved = Path(snapshot_path)
        raw = json.loads(resolved.read_text(encoding="utf-8"))
        records: list[dict[str, Any]]
        if isinstance(raw, list):
            records = raw
        elif isinstance(raw, dict) and isinstance(raw.get("exercises"), list):
            records = raw["exercises"]
        elif isinstance(raw, dict):
            records = [{"id": int(k), **v} if "id" not in v else v for k, v in raw.items() if isinstance(v, dict)]
        else:
            raise ValueError(f"Unsupported core snapshot JSON format in {resolved}")

        snapshot: dict[int, dict[str, Any]] = {}
        for rec in records:
            ex_id = int(rec["id"])
            if not include_placeholders and ex_id in CORE_E2E_PLACEHOLDER_IDS:
                continue
            snapshot[ex_id] = {
                "id": ex_id,
                "name": rec["name"],
                "muscle_group": rec.get("muscle_group"),
                "equipment": rec.get("equipment"),
                "target_muscles": list(rec.get("target_muscles") or []),
                "synergist_muscles": list(rec.get("synergist_muscles") or []),
                "movement_type": rec.get("movement_type"),
                "region": rec.get("region"),
                "root_exercise_id": rec.get("root_exercise_id"),
            }
        return snapshot

    metadata_by_name: dict[str, dict[str, Any]] = {}
    for json_path in exercises_json_paths:
        p = Path(json_path)
        if not p.exists():
            continue
        entries = json.loads(p.read_text(encoding="utf-8"))
        for entry in entries:
            if isinstance(entry, dict) and entry.get("name"):
                metadata_by_name[entry["name"].strip().lower()] = entry

    snapshot = {}
    for line in Path(principles_path).read_text(encoding="utf-8").splitlines():
        match = _PRINCIPLES_LINE_RE.match(line.strip())
        if not match:
            continue
        ex_id = int(match.group(1))
        name = match.group(2).strip()
        raw_mg = match.group(3).strip()
        raw_eq = match.group(4).strip()

        if not include_placeholders and ex_id in CORE_E2E_PLACEHOLDER_IDS:
            continue

        meta = metadata_by_name.get(name.lower())
        if meta is None:
            if not include_placeholders:
                continue
            snapshot[ex_id] = {
                "id": ex_id,
                "name": name,
                "muscle_group": None if raw_mg.lower() == "null" else raw_mg,
                "equipment": None if raw_eq.lower() == "null" else raw_eq,
                "target_muscles": [],
                "synergist_muscles": [],
                "movement_type": None,
                "region": None,
                "root_exercise_id": None,
            }
            continue

        snapshot[ex_id] = {
            "id": ex_id,
            "name": meta["name"],
            "muscle_group": meta.get("muscle_group"),
            "equipment": meta.get("equipment"),
            "target_muscles": list(meta.get("target_muscles") or []),
            "synergist_muscles": list(meta.get("synergist_muscles") or []),
            "movement_type": meta.get("movement_type"),
            "region": meta.get("region"),
            "root_exercise_id": meta.get("root_exercise_id"),
        }
    return snapshot


def normalize_equipment(raw_equipment: str) -> tuple[str, str]:
    """Map dataset equipment string to (canonical_equipment, equipment_detail_snake_case)."""
    key = _WHITESPACE_RE.sub(" ", (raw_equipment or "").strip().lower())
    if key not in EQUIPMENT_MAP:
        raise ValueError(f"Unknown dataset equipment: {raw_equipment!r}")
    return EQUIPMENT_MAP[key]


def map_category_target(category: str, target: str) -> dict[str, Any]:
    """Map dataset (category, target) pair to muscle_group, default target_muscles, and region."""
    key = (
        _WHITESPACE_RE.sub(" ", (category or "").strip().lower()),
        _WHITESPACE_RE.sub(" ", (target or "").strip().lower()),
    )
    if key not in CATEGORY_TARGET_TO_MUSCLE_GROUP:
        raise ValueError(f"Unknown dataset (category, target) pair: {key!r}")
    mapped = CATEGORY_TARGET_TO_MUSCLE_GROUP[key]
    return {
        "muscle_group": mapped["muscle_group"],
        "target_muscles": list(mapped["target_muscles"]),
        "region": mapped["region"],
    }


def map_secondary_muscles(
    secondary_muscles: Iterable[str] | None,
    *,
    exclude: Iterable[str] = (),
) -> list[str]:
    """Map dataset secondary_muscles strings to deduplicated valid muscle_metadata keys."""
    excluded = set(exclude)
    mapped: list[str] = []
    seen: set[str] = set()
    for raw in secondary_muscles or ():
        key = _WHITESPACE_RE.sub(" ", str(raw).strip().lower())
        if not key:
            continue
        if key not in SECONDARY_MUSCLE_MAP:
            raise ValueError(f"Unknown dataset secondary muscle: {raw!r}")
        for muscle_key in SECONDARY_MUSCLE_MAP[key]:
            if muscle_key not in excluded and muscle_key not in seen:
                seen.add(muscle_key)
                mapped.append(muscle_key)
    return mapped


def strip_gender_suffix(name: str) -> str:
    """Remove (male)/(female) suffixes and collapse whitespace."""
    cleaned = _GENDER_SUFFIX_RE.sub(" ", name or "")
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def normalize_dedup_key(name: str) -> str:
    """Return normalized lowercase key used for collapsing internal dataset duplicates."""
    return strip_gender_suffix(name).lower()


def _title_case_token(token: str, *, is_first: bool) -> str:
    lower = token.lower()
    if lower in _UPPERCASE_ACRONYMS:
        return _UPPERCASE_ACRONYMS[lower]

    # Preserve leading/trailing parentheses or quotes while formatting inner text.
    leading = ""
    trailing = ""
    core = token
    while core and core[0] in "([\"'":
        leading += core[0]
        core = core[1:]
    while core and core[-1] in ")]\"',.:;":
        trailing = core[-1] + trailing
        core = core[:-1]

    if not core:
        return token

    core_lower = core.lower()
    if core_lower in _UPPERCASE_ACRONYMS:
        return f"{leading}{_UPPERCASE_ACRONYMS[core_lower]}{trailing}"

    if "-" in core:
        parts = core.split("-")
        formatted = "-".join(_title_case_token(p, is_first=True) for p in parts)
        return f"{leading}{formatted}{trailing}"

    if "/" in core and not any(ch.isdigit() for ch in core):
        parts = core.split("/")
        formatted = "/".join(_title_case_token(p, is_first=True) for p in parts)
        return f"{leading}{formatted}{trailing}"

    if not is_first and not leading and core_lower in _MINOR_WORDS:
        return f"{leading}{core_lower}{trailing}"

    # Capitalize first alphabetic character (handles 3/4, 45°, etc.).
    chars = list(core_lower)
    for idx, ch in enumerate(chars):
        if ch.isalpha():
            chars[idx] = ch.upper()
            break
    return f"{leading}{''.join(chars)}{trailing}"


def clean_exercise_name(raw_name: str) -> tuple[str, list[str]]:
    """Strip (male)/(female), normalize whitespace, and format clean Title Case.

    Returns ``(clean_name, aliases)`` where ``aliases`` preserves the original raw name.
    """
    raw_trimmed = _WHITESPACE_RE.sub(" ", (raw_name or "").strip())
    stripped = strip_gender_suffix(raw_trimmed)
    tokens = stripped.split(" ") if stripped else []
    clean_title = " ".join(_title_case_token(tok, is_first=(i == 0)) for i, tok in enumerate(tokens))
    aliases: list[str] = []
    if raw_trimmed:
        aliases.append(raw_trimmed)
    if stripped and stripped != raw_trimmed and stripped != clean_title:
        aliases.append(stripped)
    return clean_title, aliases


def build_search_text(
    name: str | None,
    name_i18n: dict[str, str] | None = None,
    aliases: Iterable[str] | None = None,
    equipment_detail: str | None = None,
) -> str:
    """Build normalized, deduplicated lowercase search text matching exercises-service."""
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


def resolve_dataset_media_relpaths(record: dict[str, Any]) -> tuple[str | None, str | None]:
    """Resolve relative dataset image (.jpg) and gif (.gif) paths from a dataset record."""
    external_id = str(record.get("external_id") or record.get("id") or "").strip()

    def _pick_relpath(raw_value: Any, default_dir: str, default_ext: str) -> str | None:
        if isinstance(raw_value, str):
            trimmed = raw_value.strip()
            if trimmed and not trimmed.startswith(("http://", "https://", "/")):
                return trimmed
        if external_id:
            return f"{default_dir}/{external_id}.{default_ext}"
        return None

    image_rel = _pick_relpath(record.get("source_image_path") or record.get("image"), "images", "jpg")
    gif_rel = _pick_relpath(record.get("source_gif_path") or record.get("gif_url"), "videos", "gif")
    return image_rel, gif_rel
