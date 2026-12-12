# Tasks

## 1. Настройка приватности в accounts-service (DATA, COMPAT)

- [x] 1.1 Добавить поле `training_data_public` (`Boolean`, `server_default="true"`) в `UserSettings` (`services/accounts-service/accounts_service/models.py`), `SettingsResponse`, `SettingsUpdateRequest`, `profile_service.py` и `routers/profile.py` (`GET/PATCH /profile/settings`).
- [x] 1.2 Создать Alembic-миграцию `accounts-service` (от `20260427_rm_exp_tz`) с добавлением колонки `training_data_public` (`server_default=sa.text("true")`) и проверить сохранение существующих строк.

## 2. Публичные read-only маршруты и fail-closed проверка на gateway (ACCESS, EXEC, READY)

- [x] 2.1 Реализовать единый helper `_ensure_public_training_access` в `gateway/gateway_app/routes/analytics.py` (fail-closed при `is_public=false`, `training_data_public=false`, удалённом пользователе или сбое `accounts-service`; владелец проходит без обращения к `accounts-service`).
- [x] 2.2 Добавить read-only маршруты `GET /api/v1/profile/{user_id}/active-plan`, `GET /api/v1/profile/{user_id}/workouts`, `GET /api/v1/profile/{user_id}/workouts/{workout_id}`, выровнять проверку в `GET /api/v1/profile/aggregates` (до чтения `_PROFILE_CACHE`) и инвалидировать `_PROFILE_CACHE` при `PATCH /api/v1/profile/settings`.
- [x] 2.3 Вынести маршруты `/profile/settings` выше `/profile/{user_id}` в `gateway/gateway_app/routes/analytics.py`.

## 3. Тесты, gate и верификация

- [x] 3.1 Обновить `services/accounts-service/tests/test_accounts_service.py` (default `training_data_public=True`, `PATCH` переключение и частичный `PATCH` без сброса) и добавить контрактные тесты `gateway` на все сценарии `ACCESS`, `EXEC`, `READY` (публичный просмотр, скрытие, приватный профиль, владелец, удалённый пользователь, отказ `accounts-service`/`plans-service`/`workouts-service`, запрет мутаций, отсутствие обхода через `_PROFILE_CACHE`).
- [x] 3.2 Подключить проверку `gateway/gateway_app/routes/analytics.py` и нового spec `public-training-visibility` в `scripts/check_changed.py` и прогнать `python3 scripts/check_changed.py --worktree`.
- [x] 3.3 Заполнить таблицу Verification фактическими результатами и ограничениями и обновить `docs/architecture/system-map.md`.

## Verification

Ссылки на основания: [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), [ACCESS](../../../docs/decisions/DEC-20261112-access-contract.md), [EXEC](../../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DATA](../../../docs/decisions/DEC-20261112-data-semantics-contract.md), [READY](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [COMPAT](../../../docs/decisions/DEC-20261112-contract-compatibility.md).

Прогон 2026-12-12:
- `uv run --no-sync pytest services/accounts-service/tests tests/integration/test_public_training_visibility.py -q --tb=short` — **27 passed**.
- `(cd services/accounts-service && uv run --no-sync alembic heads)` — `20261212_training_public (head)`.
- `openspec validate --all --strict --no-interactive` — **13 passed, 0 failed**.
- Ограничения: upstream `accounts-service`/`plans-service`/`workouts-service` в тестах gateway замоканы на границе HTTP; реальный прогон Alembic `upgrade` `accounts-service` против production БД и Flutter UI не выполнялись.

| Требование | Сценарий | Проверка | Результат | Ограничения |
| --- | --- | --- | --- | --- |
| `public-training-visibility` / Настройка приватности тренировочных данных | Значение по умолчанию для существующих и новых пользователей | `test_accounts_service.py::test_get_and_patch_settings` + `alembic heads` (`20261212_training_public`, `server_default=true`) | passed (2026-12-12) | Миграция на production БД не применялась |
| `public-training-visibility` / Настройка приватности тренировочных данных | Скрытие и повторное открытие тренировочных данных владельцем | `test_accounts_service.py::test_get_and_patch_settings` (`training_data_public: False`, частичный PATCH без сброса) | passed (2026-12-12) | — |
| `public-training-visibility` / Публичный read-only просмотр активного плана, тренировок и агрегатов | Просмотр публичных тренировок и активного плана другого пользователя | `test_public_training_visibility.py::test_public_training_visibility_allowed_for_public_profile` | passed (2026-12-12) | Upstream сервисы замоканы |
| `public-training-visibility` / Публичный read-only просмотр активного плана, тренировок и агрегатов | Отказ при скрытии тренировок или приватном профиле | `test_public_training_visibility.py::test_public_training_visibility_blocked_when_hidden_or_private_even_with_warm_cache` | passed (2026-12-12) | Проверено с прогретым `_PROFILE_CACHE` |
| `public-training-visibility` / Публичный read-only просмотр активного плана, тренировок и агрегатов | Владелец сохраняет доступ к собственным данным при скрытии | `test_public_training_visibility.py::test_owner_retains_access_when_hidden_and_accounts_down` | passed (2026-12-12) | Проверено при отказе `accounts-service` |
| `public-training-visibility` / Публичный read-only просмотр активного плана, тренировок и агрегатов | Несуществующий или удалённый пользователь и отказ зависимости | `test_public_training_visibility.py::test_owner_retains_access_when_hidden_and_accounts_down`, `test_deleted_user_and_upstream_errors_and_no_mutations` | passed (2026-12-12) | `410` и `502` fail-closed |
| `public-training-visibility` / Публичный read-only просмотр активного плана, тренировок и агрегатов | Ошибка upstream не маскируется под пустой результат | `test_public_training_visibility.py::test_deleted_user_and_upstream_errors_and_no_mutations` (`503` от `workouts-service`) | passed (2026-12-12) | — |
| `public-training-visibility` / Разделение публичного просмотра и прав активного тренера | Запрет мутаций через публичные маршруты профиля | `test_public_training_visibility.py::test_deleted_user_and_upstream_errors_and_no_mutations` (`POST`/`PUT`/`PATCH`/`DELETE` → `405`) | passed (2026-12-12) | — |
