# Proposal: Telegram Bot Integration with Main WorkoutApp REST API

## Why

По принятому решению владельца (`docs/decisions/DEC-20261213-client-surfaces-and-l10n-scope.md`) и запрету SQLite для рабочих данных (`docs/decisions/DEC-20261112-postgresql-without-sqlite-fallback.md`) Telegram-бот (`tg_bot/`) не должен жить на изолированной локальной SQLite `bot.db` с дублирующимися ORM-моделями. Бот должен работать через основной `gateway` REST API, чтобы максимумы (1RM), планы, тренировки и экспорт пользователя были едиными с Flutter/Web-клиентом.

## What Changes

- **HTTP-клиент основного API (`tg_bot/bot/services/api_client.py`):**
  - Асинхронный `WorkoutApiClient` на `httpx.AsyncClient` с конфигурацией `GATEWAY_BASE_URL` (по умолчанию `http://localhost:8000`) и `INTERNAL_GATEWAY_SECRET` + заголовок `X-User-Id` (поддержка инъекции `httpx.AsyncBaseTransport` для тестов).
  - Методы: `get_user_maxes`, `create_user_max`, `get_active_applied_plan`, `list_calendar_plans`, `apply_calendar_plan`, `cancel_applied_plan`, `get_next_workout`, `start_workout`, `finish_workout`, `list_workouts`.
  - Явная обработка недоступности API (`WorkoutApiError` / `WorkoutApiUnavailableError`) без fallback на локальную SQLite (`READY` + `DEC-20261112-postgresql-without-sqlite-fallback`).
- **Привязка пользователя (`tg_bot/bot/services/account_link.py`):**
  - Разрешение `telegram_id` → `user_id` основного приложения (по умолчанию `tg:<telegram_id>`, с возможностью привязать свой основной `uid` командой `/link <uid>` или env-картой `TG_USER_LINKS`).
- **Миграция хендлеров и точки входа (`tg_bot/bot/handlers/{base,maxes,plans,workout,export}.py`, `tg_bot/main.py`):**
  - Перевести `/start`, `/link`, `/maxes`, `/add_max`, `/multi_maxes`, `/plans`, `apply_plan_*`, `drop_plan:*`, `/workout`, завершение тренировки и `/export` на `WorkoutApiClient`, убрав обращения к `bot.models.database.async_session` / `bot.db`.
  - Обновить `tg_bot/README.md` и `tg_bot/pyproject.toml` (добавить `httpx`).
- **Тесты (`tg_bot/tests/test_api_integration.py`):**
  - Покрыть `WorkoutApiClient`, `AccountLinkStore` и ключевые хендлеры (`/maxes`, `/add_max`, `/plans`, `/workout`, `/export`, `/link`, обработку недоступности gateway) с `httpx.MockTransport` без SQLite.

## Capabilities

### New Capabilities
- `tg-bot-api-integration`: интеграция `tg_bot` с основным REST API через `gateway`, управление привязкой пользователя (`/link`) и явная обработка отказов API без локальной SQLite.

## Impact

- `tg_bot/main.py`, `tg_bot/README.md`, `tg_bot/pyproject.toml`
- `tg_bot/bot/services/api_client.py`, `tg_bot/bot/services/account_link.py`
- `tg_bot/bot/handlers/{base,maxes,plans,workout,export}.py`
- `tg_bot/tests/test_api_integration.py`
- Применимые контракты: `ACCESS`, `READY`, `COMPAT`, `DEC-20261112-postgresql-without-sqlite-fallback`, `DEC-20261213-client-surfaces-and-l10n-scope`.
