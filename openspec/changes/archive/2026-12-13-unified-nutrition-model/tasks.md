# Tasks: Unified Nutrition Model & Live PostgreSQL Migration (Backend)

## 1. Model, Schemas, Services & Routes
- [x] 1.1 Add `NutritionTargetModel` to `services/workouts-service/workouts_service/supplements/models.py`.
- [x] 1.2 Add `NutritionTargetUpsert`, `NutritionTargetResponse`, `NutritionDailyTotals`, and `NutritionOverviewResponse` to `supplements/schemas.py`.
- [x] 1.3 Add `get_nutrition_target`, `upsert_nutrition_target`, `get_nutrition_overview` to `supplements/services.py` and wire `GET/PUT /target` and `GET /overview` in `supplements/routers.py` (using `get_current_user_id`).
- [x] 1.4 Add gateway proxy routes for `GET/PUT /supplements/target` and `GET /supplements/overview` in `gateway/gateway_app/routes/workouts.py`.

## 2. Live PostgreSQL Migration & Tests
- [x] 2.1 Create `services/workouts-service/workouts_service/supplements/migrate_supplements_pg.py` and run it against live local PostgreSQL `workout_supplements`.
- [x] 2.2 Create `services/workouts-service/tests/test_unified_nutrition.py` verifying target CRUD isolation (`ACCESS`), daily overview math (`DATA`), gateway route alignment, and real PostgreSQL idempotent migration + round-trip.
- [x] 2.3 Run pytest (`test_unified_nutrition.py`, `test_supplements_boundary.py`) and record actual verification evidence below.

## Verification Evidence

| Requirement | Scenario | Check | Result | Limitations |
| --- | --- | --- | --- | --- |
| Unified personal nutrition targets and daily intake overview | User upserts personal nutrition target and reads unified daily overview; Actor B sees `target: null`, zero totals, empty sessions; gateway routes align | `PYTHONPATH=services/workouts-service:libs/backend-common .venv/bin/python -m pytest services/workouts-service/tests/test_unified_nutrition.py services/workouts-service/tests/test_supplements_boundary.py -v` | Passed (`14 passed in 1.02s`) | Unit/contract tests use isolated in-test session override for fast isolation checks; gateway proxy verified via AST route alignment rather than live gateway HTTP process. |
| Idempotent PostgreSQL migration upgrades session_data.user_id to VARCHAR(128) | Migration applies cleanly twice to live local PostgreSQL `workout_supplements`, upgrades `session_data.user_id` to `character varying(128)` with `ix_session_data_user_id`, creates `nutrition_targets`, and supports string-UID CRUD round-trip | `python -m workouts_service.supplements.migrate_supplements_pg --url postgresql://localhost/workout_supplements` (run twice) + `psql -d workout_supplements -c "\d session_data" -c "\d nutrition_targets"` + `test_live_postgresql_migration_idempotency_and_string_uid_roundtrip` | Passed (run 1: `altered_user_id: true`, run 2: `altered_user_id: false`; `session_data.user_id` is `character varying(128)` + `ix_session_data_user_id`; `nutrition_targets` created with unique `ix_nutrition_targets_user_id`; synthetic test rows cleaned up to 0) | Verified on local PostgreSQL `workout_supplements`; production/staging DB migration must still be executed during deployment. |
