# Tasks: Nutrition & Supplements Boundary (Backend)

## 1. Gateway Routing Fix (`OBS-12`)
- [x] 1.1 Update all `/supplements/*` proxy handlers in `gateway/gateway_app/routes/workouts.py` to forward to `{gateway_main.WORKOUTS_SERVICE_URL}/workouts/supplements/...` and change `get_sessions_by_user_id_gateway`'s `user_id` param from `int` to `str`.

## 2. PostgreSQL-Only Supplements Storage (`OBS-01` / `READY`)
- [x] 2.1 Update `services/workouts-service/workouts_service/supplements/models.py`: remove `sqlite:///:memory:` fallback, resolve only PostgreSQL URL (`SUPPLEMENTS_DATABASE_URL` or normalized `WORKOUTS_DATABASE_URL`), keep `SessionLocal = None` with explicit reason on missing/invalid/unreachable DB so `workouts-service` remains importable, and change `SessionDataModel.user_id` to `String(128)`.
- [x] 2.2 Update `services/workouts-service/workouts_service/supplements/routers.py:get_db()` to return HTTP `503` when `SessionLocal is None` or PostgreSQL is unreachable.

## 3. Principal-Scoped Sessions & Shared Food Semantics (`OBS-02` / `ACCESS` / `DATA`)
- [x] 3.1 Update `services/workouts-service/workouts_service/supplements/schemas.py`: make `SessionData.user_id: str | None = None`, `SessionDataResponse.user_id: str`, and allow snapshot fields (`type`, `calories`, `proteins`, `fats`, `carbs`, `weight_g`) on `BaseEntry` (`ConfigDict(extra="allow")`).
- [x] 3.2 Update `services/workouts-service/workouts_service/supplements/services.py` and `routers.py`: inject `get_current_user_id`, bind `POST /session` to trusted `user_id`, restrict `GET /session`, `GET /session/user/{user_id}`, `GET/PUT/DELETE /session/{session_id}`, `GET /session/workout/{workout_id}`, and `GET /session/applied-plan-workout/{id}` to owner `user_id`, and require authentication on catalog mutations.

## 4. Verification & Evidence
- [x] 4.1 Create `services/workouts-service/tests/test_supplements_boundary.py` covering:
  - missing/non-PostgreSQL/unreachable URL does NOT create a SQLite engine and returns HTTP `503` while non-supplements routes remain unaffected;
  - static/contract verification that `gateway/gateway_app/routes/workouts.py` forwards to `/workouts/supplements/...` matching `workouts_service/main.py`;
  - `ACCESS`: Actor A cannot spoof `user_id`, list Actor B's sessions, or read/update/delete Actor B's session (`403` on `/session/user/{actor_b}`, `404` on foreign session IDs);
  - `DATA` (`DEC-20261112-shared-foods-personal-diets`): shared `food` item used by Actor A and Actor B; editing/deleting Actor A's session preserves Actor B's session and the shared `food` record.
- [x] 4.2 Run `PYTHONPATH=services/workouts-service:libs/backend-common .venv/bin/python -m pytest services/workouts-service/tests/test_supplements_boundary.py -v` and `openspec validate --all --strict --no-interactive`.
- [x] 4.3 Fill in the verification evidence table below with actual commands, results, and limitations.

## Verification Evidence

| Requirement | Scenario | Check | Result | Limitations |
| --- | --- | --- | --- | --- |
| Gateway proxies supplements routes to workouts-service under /workouts/supplements | Gateway supplements upstream paths match workouts-service mounted routes | `PYTHONPATH=services/workouts-service:libs/backend-common .venv/bin/python -m pytest services/workouts-service/tests/test_supplements_boundary.py -v` (`test_gateway_supplements_routes_match_workouts_service`) | passed (1/1) | Static AST verification against live mounted `workouts_service.main.app.routes`; end-to-end HTTP hop through a running gateway container was not executed. |
| Supplements storage rejects SQLite fallback and surfaces explicit unavailability | Missing or unreachable PostgreSQL URL fails explicitly without SQLite fallback | `PYTHONPATH=services/workouts-service:libs/backend-common .venv/bin/python -m pytest services/workouts-service/tests/test_supplements_boundary.py -v` (`test_resolve_postgres_url_normalizes_and_rejects_non_postgres`, `test_missing_sqlite_or_unreachable_db_returns_503_without_sqlite_fallback[None|""|sqlite|unreachable-pg]`, `test_operational_error_during_query_returns_503`) | passed (6/6) | Verified against missing, SQLite, unreachable `127.0.0.1:1`, and simulated `OperationalError`; no live PostgreSQL instance was started in this session. |
| Personal nutrition session isolation with shared food catalog | Actor A cannot read, modify, or delete Actor B sessions and cannot spoof user_id | `PYTHONPATH=services/workouts-service:libs/backend-common .venv/bin/python -m pytest services/workouts-service/tests/test_supplements_boundary.py -v` (`test_access_isolation_and_anti_spoofing`) | passed (1/1) | Uses test-only `get_db` dependency override (isolated in-test DB) rather than a live PostgreSQL server; existing deployed DBs require `ALTER TABLE session_data ALTER COLUMN user_id TYPE VARCHAR(128) USING user_id::text;`. |
| Personal nutrition session isolation with shared food catalog | Editing or deleting a food entry in Actor A session preserves Actor B session and shared food item | `PYTHONPATH=services/workouts-service:libs/backend-common .venv/bin/python -m pytest services/workouts-service/tests/test_supplements_boundary.py -v` (`test_shared_food_preserved_across_personal_session_edits_and_deletes`) | passed (1/1) | Uses test-only `get_db` dependency override rather than a live PostgreSQL server. |

Additional regression & structural checks:
- `PYTHONPATH=services/workouts-service:libs/backend-common .venv/bin/python -m pytest services/workouts-service/tests/test_workouts_service.py -v` → **13 passed**.
- `openspec validate --all --strict --no-interactive` → **18 passed, 0 failed**.
