# Design: Nutrition & Supplements Boundary, PostgreSQL-Only Storage & Routing

## 1. Gateway ↔ Workouts Route Alignment (`OBS-12`)
- `workouts_service/main.py` mounts `supplements_router` (`prefix="/supplements"`) with `prefix="/workouts"` → effective path `/workouts/supplements/...`.
- Update all 23 proxy calls in `gateway/gateway_app/routes/workouts.py` (lines ~1498–1710) from `{gateway_main.WORKOUTS_SERVICE_URL}/supplements/...` to `{gateway_main.WORKOUTS_SERVICE_URL}/workouts/supplements/...`.
- Change `get_sessions_by_user_id_gateway(user_id: str, request: Request)` parameter type from `int` to `str`.

## 2. READY: PostgreSQL-Only Engine Without SQLite Fallback (`OBS-01`)
In `services/workouts-service/workouts_service/supplements/models.py`:
- Helper `_resolve_supplements_postgres_url() -> str | None`:
  - Reads `settings.SUPPLEMENTS_DATABASE_URL` or `os.getenv("SUPPLEMENTS_DATABASE_URL")`.
  - If unset, falls back to `settings.WORKOUTS_DATABASE_URL` or `os.getenv("DATABASE_URL")`, normalizing `postgresql+asyncpg://` → `postgresql://` (sync SQLAlchemy driver) and `host.docker.internal` → `localhost` outside Docker.
  - Validates that the resolved URL scheme starts with `postgresql` / `postgres` (`postgres://` → `postgresql://`). Any `sqlite` URL or empty string returns `None` and records an explicit configuration error reason.
- Lazy / safe initialization:
  - Do NOT create `sqlite:///:memory:` under any circumstance.
  - Keep module-level `engine: Engine | None = None`, `SessionLocal: sessionmaker | None = None`, `_db_unavailable_reason: str | None = None`, plus a helper `init_supplements_db(url: str | None = None)` and `get_supplements_session_factory()`.
  - On missing/non-PostgreSQL URL or connection failure during engine setup, set `SessionLocal = None` and record `_db_unavailable_reason` (log warning) so the rest of `workouts-service` continues running (`READY` isolation).
  - In `supplements/routers.py:get_db()`: if `SessionLocal is None`, raise `HTTPException(status_code=503, detail="Supplements database is unavailable (PostgreSQL required)")`. Also wrap SQLAlchemy `OperationalError` on session usage into `503`.

## 3. ACCESS & DATA: Principal-Scoped Personal Sessions (`OBS-02`)
- `SessionDataModel.user_id`: change from `Mapped[int] = mapped_column(Integer)` to `Mapped[str] = mapped_column(String(128), nullable=False, index=True)`.
- `SessionData` input schema: `user_id: str | None = None` (optional for client compatibility; ignored on write in favor of `current_user_id`). `SessionDataResponse.user_id: str`.
- `BaseEntry`: preserve extra fields (`model_config = ConfigDict(extra="allow")`) or keep `type`/`calories`/`proteins`/`fats`/`carbs`/`weight_g` snapshot fields intact when Flutter submits food/supplement/medication entries! (Important: Flutter `nutrition_plan_create.dart` sends `{...item, 'type': type, 'dosage': newDosage}` inside `entries`, and `nutrition_plan_detail.dart` reads `calories`/`proteins`/`fats`/`carbs`/`type` from `entries`!)
- Router handlers in `supplements/routers.py`:
  - Import `get_current_user_id` from `..dependencies`.
  - All `/session*` endpoints inject `user_id: str = Depends(get_current_user_id)`.
  - `POST /session`: `create_session(db, payload, user_id=user_id)` sets `SessionDataModel.user_id = user_id` unconditionally.
  - `GET /session`: returns `get_sessions_by_user_id(db, user_id)` (never all users' sessions).
  - `GET /session/user/{path_user_id}`: if `path_user_id != user_id`, raise `HTTPException(403, "Access denied")`; else return `get_sessions_by_user_id(db, user_id)`.
  - `GET /session/{session_id}`, `PUT /session/{session_id}`, `DELETE /session/{session_id}`: filter by `(session_id, user_id)` — return `404` if not found for this owner.
  - `GET /session/workout/{workout_id}` and `GET /session/applied-plan-workout/{applied_plan_workout_id}`: filter by `(..., user_id)` — return `404` if not found for this owner.
  - Catalog endpoints (`POST/PUT/DELETE` on `/food`, `/supplement`, `/medication`) also require authenticated `Depends(get_current_user_id)`.

## 4. Compatibility & Migration Note
- Existing PostgreSQL databases with an integer `session_data.user_id` column will require an `ALTER TABLE session_data ALTER COLUMN user_id TYPE VARCHAR(128) USING user_id::text;` migration in deployed environments (recorded in `tasks.md` limitations if no live DB migration is run here).
