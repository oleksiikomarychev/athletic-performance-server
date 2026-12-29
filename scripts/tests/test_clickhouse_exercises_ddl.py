"""Schema and DDL consistency tests for ClickHouse exercise_list CDC & analytics views."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW_EXERCISES_SQL = ROOT / "analytics/clickhouse/init/05_raw_exercises.sql"
ANALYTICS_VIEWS_SQL = ROOT / "analytics/clickhouse/init/10_analytics_views.sql"
REFRESH_VIEWS_SQL = ROOT / "analytics/clickhouse/init/11_refresh_views.sql"
MIGRATION_SQL = ROOT / "analytics/clickhouse/migrations/2026_12_24_expand_exercise_list.sql"
CONNECTOR_JSON = ROOT / "analytics/debezium/connectors/exercises-connector.json"

NEW_CATALOG_COLUMNS: dict[str, str] = {
    "external_source": "Nullable(String)",
    "external_id": "Nullable(String)",
    "equipment_detail": "Nullable(String)",
    "catalog_tier": "LowCardinality(Nullable(String))",
}


def _strip_comments(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


def _split_top_level_csv(body: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for ch in body:
        if ch == "(":
            depth += 1
            current.append(ch)
        elif ch == ")":
            depth -= 1
            current.append(ch)
        elif ch == "," and depth == 0:
            item = "".join(current).strip()
            if item:
                parts.append(item)
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _extract_create_table(sql: str, table_name: str) -> tuple[list[tuple[str, str]], str]:
    clean = _strip_comments(sql)
    pattern = re.compile(
        rf"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{re.escape(table_name)}\s*\(",
        re.IGNORECASE,
    )
    match = pattern.search(clean)
    assert match is not None, f"CREATE TABLE {table_name} not found"

    idx = match.end()
    depth = 1
    while idx < len(clean) and depth > 0:
        if clean[idx] == "(":
            depth += 1
        elif clean[idx] == ")":
            depth -= 1
        idx += 1
    assert depth == 0, f"Unbalanced parentheses in CREATE TABLE {table_name}"

    columns_body = clean[match.end() : idx - 1]
    tail_end = clean.find(";", idx)
    assert tail_end != -1, f"Missing terminating semicolon for CREATE TABLE {table_name}"
    tail = clean[idx:tail_end].strip()

    columns: list[tuple[str, str]] = []
    for raw_col in _split_top_level_csv(columns_body):
        col_parts = raw_col.split(None, 1)
        assert len(col_parts) == 2, f"Malformed column definition: {raw_col!r}"
        col_name = col_parts[0].strip("`")
        col_type = re.sub(r"\s+", " ", col_parts[1].strip())
        columns.append((col_name, col_type))

    return columns, tail


def _parse_settings(tail: str) -> dict[str, str]:
    match = re.search(r"\bSETTINGS\b(.*)", tail, flags=re.IGNORECASE | re.DOTALL)
    assert match is not None, f"SETTINGS block not found in: {tail!r}"
    settings: dict[str, str] = {}
    for entry in _split_top_level_csv(match.group(1)):
        key, sep, value = entry.partition("=")
        assert sep == "=", f"Malformed setting entry: {entry!r}"
        settings[key.strip()] = value.strip().strip("'")
    return settings


def _extract_mv_select_columns(sql: str, view_name: str, target_table: str, source_table: str) -> list[str]:
    clean = _strip_comments(sql)
    pattern = re.compile(
        rf"CREATE\s+MATERIALIZED\s+VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?{re.escape(view_name)}\s+"
        rf"TO\s+{re.escape(target_table)}\s+AS\s+SELECT\s+(.*?)\s+FROM\s+{re.escape(source_table)}\s*;",
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(clean)
    assert match is not None, f"MATERIALIZED VIEW {view_name} TO {target_table} FROM {source_table} not found"
    select_body = match.group(1).strip()
    assert select_body != "*", f"{view_name} must select explicit columns instead of SELECT *"
    return [_projected_column_name(expr) for expr in _split_top_level_csv(select_body)]


def _extract_insert_select(sql: str, target_table: str) -> tuple[list[str], str]:
    clean = _strip_comments(sql)
    pattern = re.compile(
        rf"INSERT\s+INTO\s+{re.escape(target_table)}\s+SELECT\s+(.*?)\s+(FROM\s+.*?);",
        re.IGNORECASE | re.DOTALL,
    )
    match = pattern.search(clean)
    assert match is not None, f"INSERT INTO {target_table} SELECT ... not found"
    select_exprs = _split_top_level_csv(match.group(1))
    projected = [_projected_column_name(expr) for expr in select_exprs]
    from_clause = re.sub(r"\s+", " ", match.group(2).strip())
    return projected, from_clause


def _projected_column_name(expr: str) -> str:
    alias_match = re.search(r"\bAS\s+(`?[A-Za-z_][A-Za-z0-9_]*`?)\s*$", expr, flags=re.IGNORECASE)
    if alias_match:
        return alias_match.group(1).strip("`")
    token = expr.strip().split(".")[-1].strip("`")
    return token


def _extract_alter_add_columns(sql: str, table_name: str) -> dict[str, tuple[str, str | None]]:
    clean = _strip_comments(sql)
    pattern = re.compile(
        rf"ALTER\s+TABLE\s+{re.escape(table_name)}\s+"
        r"ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+"
        r"(`?[A-Za-z_][A-Za-z0-9_]*`?)\s+"
        r"([A-Za-z0-9_()]+)"
        r"(?:\s+AFTER\s+(`?[A-Za-z_][A-Za-z0-9_]*`?))?\s*;",
        re.IGNORECASE,
    )
    found: dict[str, tuple[str, str | None]] = {}
    for match in pattern.finditer(clean):
        col_name = match.group(1).strip("`")
        col_type = re.sub(r"\s+", " ", match.group(2).strip())
        after_col = match.group(3).strip("`") if match.group(3) else None
        found[col_name] = (col_type, after_col)
    return found


def test_raw_exercise_list_and_kafka_schema_consistent() -> None:
    sql = RAW_EXERCISES_SQL.read_text(encoding="utf-8")
    raw_cols, raw_tail = _extract_create_table(sql, "raw.exercise_list")
    kafka_cols, kafka_tail = _extract_create_table(sql, "raw.exercise_list_kafka")

    raw_col_map = dict(raw_cols)
    kafka_col_map = dict(kafka_cols)

    for col_name, expected_type in NEW_CATALOG_COLUMNS.items():
        assert raw_col_map.get(col_name) == expected_type, f"raw.exercise_list missing/mismatched {col_name}"
        assert kafka_col_map.get(col_name) == expected_type, f"raw.exercise_list_kafka missing/mismatched {col_name}"

    assert raw_col_map["_version"] == "UInt64 MATERIALIZED __source_ts_ms"
    assert "ENGINE = ReplacingMergeTree(_version)" in raw_tail
    assert "ORDER BY id" in raw_tail

    non_materialized_raw_cols = [(name, col_type) for name, col_type in raw_cols if "MATERIALIZED" not in col_type]
    assert kafka_cols == non_materialized_raw_cols

    settings = _parse_settings(kafka_tail)
    assert settings.get("kafka_format") == "JSONEachRow"
    assert settings.get("input_format_skip_unknown_fields") == "1"

    connector = json.loads(CONNECTOR_JSON.read_text(encoding="utf-8"))
    topic_prefix = connector["config"]["topic.prefix"]
    assert settings.get("kafka_topic_list") == f"{topic_prefix}.public.exercise_list"


def test_raw_exercise_list_mv_matches_table_column_order() -> None:
    sql = RAW_EXERCISES_SQL.read_text(encoding="utf-8")
    raw_cols, _ = _extract_create_table(sql, "raw.exercise_list")
    expected_mv_cols = [name for name, col_type in raw_cols if "MATERIALIZED" not in col_type]

    mv_cols = _extract_mv_select_columns(sql, "raw.exercise_list_mv", "raw.exercise_list", "raw.exercise_list_kafka")
    assert mv_cols == expected_mv_cols


def test_dim_exercises_and_refresh_query_match_exactly() -> None:
    views_sql = ANALYTICS_VIEWS_SQL.read_text(encoding="utf-8")
    refresh_sql = REFRESH_VIEWS_SQL.read_text(encoding="utf-8")

    dim_cols, dim_tail = _extract_create_table(views_sql, "analytics.dim_exercises")
    dim_col_map = dict(dim_cols)

    for col_name, expected_type in NEW_CATALOG_COLUMNS.items():
        assert dim_col_map.get(col_name) == expected_type, f"analytics.dim_exercises missing/mismatched {col_name}"

    assert dim_col_map["_version"] == "UInt64"
    assert "ENGINE = ReplacingMergeTree(_version)" in dim_tail
    assert "ORDER BY exercise_id" in dim_tail

    projected_cols, from_clause = _extract_insert_select(refresh_sql, "analytics.dim_exercises")
    assert projected_cols == [name for name, _ in dim_cols]
    assert "FROM raw.exercise_list FINAL" in from_clause
    assert "WHERE __op != 'd'" in from_clause


def test_migration_sql_is_idempotent_ordered_and_matches_init_ddl() -> None:
    assert MIGRATION_SQL.is_file(), f"Migration file not found: {MIGRATION_SQL}"
    migration_sql = MIGRATION_SQL.read_text(encoding="utf-8")
    init_sql = RAW_EXERCISES_SQL.read_text(encoding="utf-8")
    clean_migration = _strip_comments(migration_sql)

    raw_alters = _extract_alter_add_columns(migration_sql, "raw.exercise_list")
    dim_alters = _extract_alter_add_columns(migration_sql, "analytics.dim_exercises")

    expected_after_chain = {
        "external_source": "synergist_muscles",
        "external_id": "external_source",
        "equipment_detail": "external_id",
        "catalog_tier": "equipment_detail",
    }
    for col_name, expected_type in NEW_CATALOG_COLUMNS.items():
        assert raw_alters.get(col_name) == (expected_type, expected_after_chain[col_name])
        assert dim_alters.get(col_name) == (expected_type, expected_after_chain[col_name])

    init_kafka_cols, init_kafka_tail = _extract_create_table(init_sql, "raw.exercise_list_kafka")
    mig_kafka_cols, mig_kafka_tail = _extract_create_table(migration_sql, "raw.exercise_list_kafka")
    assert mig_kafka_cols == init_kafka_cols
    assert _parse_settings(mig_kafka_tail) == _parse_settings(init_kafka_tail)
    assert _parse_settings(mig_kafka_tail).get("input_format_skip_unknown_fields") == "1"

    init_mv_cols = _extract_mv_select_columns(
        init_sql, "raw.exercise_list_mv", "raw.exercise_list", "raw.exercise_list_kafka"
    )
    mig_mv_cols = _extract_mv_select_columns(
        migration_sql, "raw.exercise_list_mv", "raw.exercise_list", "raw.exercise_list_kafka"
    )
    assert mig_mv_cols == init_mv_cols

    # Verify strict execution order: ALTER tables -> DROP VIEW -> DROP TABLE -> CREATE TABLE -> CREATE MV
    pos_alter_raw = clean_migration.index("ALTER TABLE raw.exercise_list")
    pos_alter_dim = clean_migration.index("ALTER TABLE analytics.dim_exercises")
    pos_drop_mv = clean_migration.index("DROP VIEW IF EXISTS raw.exercise_list_mv;")
    pos_drop_kafka = clean_migration.index("DROP TABLE IF EXISTS raw.exercise_list_kafka;")
    pos_create_kafka = clean_migration.index("CREATE TABLE IF NOT EXISTS raw.exercise_list_kafka")
    pos_create_mv = clean_migration.index("CREATE MATERIALIZED VIEW IF NOT EXISTS raw.exercise_list_mv")

    assert pos_alter_raw < pos_drop_mv
    assert pos_alter_dim < pos_drop_mv
    assert pos_drop_mv < pos_drop_kafka < pos_create_kafka < pos_create_mv
