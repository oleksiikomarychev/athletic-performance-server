# Design: Unified Nutrition Model & Live PostgreSQL Migration

## 1. Data Model (`supplements/models.py`)
- `NutritionTargetModel`:
  - `id: int` PK
  - `user_id: String(128)` unique, index, not null
  - `daily_calories: float` default 0
  - `daily_proteins_g: float` default 0
  - `daily_fats_g: float` default 0
  - `daily_carbs_g: float` default 0
  - `source_plan_id: int | None`
  - `notes: str | None`
  - `updated_at: datetime`

## 2. Aggregation & Overview Semantics (`DATA`)
- For `GET /workouts/supplements/overview?date=YYYY-MM-DD` (defaults to today UTC if omitted):
  - Filters `SessionDataModel` by `user_id == current_user_id` and `date` within `[start_of_day, next_day)`.
  - Sums `calories`, `proteins` (also accepting `protein` key for compatibility), `fats` (`fat`), `carbs` across `session.entries` (non-negative floats).
  - If `target` exists, `remaining = {calories: target - actual, ...}` (signed delta so overages are visible as negative numbers); if `target is None`, `remaining = None`.

## 3. Idempotent PostgreSQL Migration (`supplements/migrate_supplements_pg.py`)
- Rejects SQLite URLs (`ValueError`).
- Runs inside a transaction on PostgreSQL:
  - Inspects `information_schema.columns` for `session_data.user_id`; if `data_type != 'character varying'`, executes `ALTER TABLE session_data ALTER COLUMN user_id TYPE VARCHAR(128) USING user_id::text;`.
  - Executes `CREATE INDEX IF NOT EXISTS ix_session_data_user_id ON session_data (user_id);`.
  - Calls `SupplementsBase.metadata.create_all(engine, tables=[NutritionTargetModel.__table__])` (or `create_all`).
