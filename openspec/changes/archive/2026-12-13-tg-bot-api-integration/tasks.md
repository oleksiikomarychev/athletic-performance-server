# Tasks: Telegram Bot Integration with Main REST API

## 1. API Client & Account Linking
- [x] 1.1 Create `tg_bot/bot/services/api_client.py` (`WorkoutApiClient` over `httpx.AsyncClient` with `GATEWAY_BASE_URL`, `X-Internal-Secret`, `X-User-Id`, and explicit error types).
- [x] 1.2 Create `tg_bot/bot/services/account_link.py` supporting `/link <uid>` and `TG_USER_LINKS` mapping.

## 2. Migrate Bot Handlers & Entrypoint
- [x] 2.1 Update `tg_bot/bot/handlers/base.py`, `maxes.py`, `plans.py`, `workout.py`, `export.py` and `tg_bot/main.py` to use `WorkoutApiClient` without SQLite `async_session()` / `bot.db`.
- [x] 2.2 Update `tg_bot/pyproject.toml` (`httpx`) and `tg_bot/README.md`.

## 3. Verification & Evidence
- [x] 3.1 Create `tg_bot/tests/test_api_integration.py` covering `WorkoutApiClient`, `/link`, `/maxes`, `/plans`, `/workout`, `/export`, and gateway-unavailable error handling via `httpx.MockTransport` without SQLite.
- [x] 3.2 Run `PYTHONPATH=tg_bot .venv/bin/python -m pytest tg_bot/tests/test_api_integration.py -v` and record actual verification results below.

## Verification Evidence

| Requirement | Scenario | Check | Result | Limitations |
| --- | --- | --- | --- | --- |
| Telegram bot communicates exclusively with main WorkoutApp REST API without local SQLite domain storage | /maxes and /add_max read and persist 1RM records via main REST API | `PYTHONPATH=tg_bot .venv/bin/python -m pytest tg_bot/tests/test_api_integration.py -v` (`test_account_link_default_env_and_runtime_precedence`, `test_link_and_start_commands`, `test_api_client_headers_and_all_gateway_routes`, `test_maxes_and_add_max_handlers_use_gateway_only`) | passed (10/10 passed in suite; verified `GET/POST /api/v1/user-max/` with `X-User-Id` & `X-Internal-Secret` and monkeypatched `sqlite3.connect` forbidden) | Mocked gateway HTTP transport (`httpx.MockTransport`); no live `gateway` + PostgreSQL container E2E run |
| Telegram bot communicates exclusively with main WorkoutApp REST API without local SQLite domain storage | /plans, /workout, and /export use live main API data and surface explicit errors on gateway failure | `PYTHONPATH=tg_bot .venv/bin/python -m pytest tg_bot/tests/test_api_integration.py -v` (`test_api_client_error_classification_and_optional_secret`, `test_plans_handlers_active_list_apply_and_drop`, `test_workout_and_export_handlers`, `test_handlers_surface_explicit_unavailability_error_without_sqlite[503]`, `test_handlers_surface_explicit_unavailability_error_without_sqlite[connect_error]`, `test_main_on_shutdown_closes_api_client`) | passed (10/10 passed in suite; verified `/plans`, `apply_plan_*`, `drop_plan:*`, `/workout`, `start_workout:*`, `finish_workout:*`, `/export`, 503/ConnectError Ukrainian error replies, and zero SQLite access) | Mocked gateway HTTP transport (`httpx.MockTransport`); Telegram Bot API polling and live gateway auth middleware not exercised end-to-end |
