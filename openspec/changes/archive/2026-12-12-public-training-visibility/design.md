# Design

## Context

Change реализует второй контур из [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md): публичный read-only доступ к тренировкам и текущему активному плану пользователя с возможностью скрыть их в настройках приватности.

Наблюдаемое текущее состояние:
- `accounts-service`: `UserProfile` содержит `is_public` (`server_default="true"`), `UserSettings` хранит пользовательские настройки (`unit_system`, `locale`, `timezone`, `notifications_enabled`).
- `gateway/gateway_app/routes/analytics.py`: `GET /api/v1/profile/aggregates` уже реализует кросс-пользовательскую проверку через `gateway_main._fetch_target_profile(user_id)` и кеширование `_PROFILE_CACHE`.
- `plans-service` (`GET /plans/applied-plans/active`) и `workouts-service` (`GET /workouts/`, `GET /workouts/{workout_id}`) работают по доверенному заголовку `X-User-Id`.

## Goals / Non-Goals

**Goals:**
- Добавить настройку `training_data_public` (`Boolean`, default `true`) в `accounts-service` с обратно совместимой Alembic-миграцией.
- Добавить на `gateway` единую fail-closed проверку приватности и 3 публичных read-only маршрута (`/profile/{user_id}/active-plan`, `/profile/{user_id}/workouts`, `/profile/{user_id}/workouts/{workout_id}`), а также выровнять `/profile/aggregates`.
- Гарантировать отсутствие утечки данных через кеш агрегатов и при отказе `accounts-service`.

**Non-Goals:**
- Изменение логики `crm-service` (активный тренер уже имеет доступ по `coaching-relationships` независимо от `training_data_public`).
- Фильтрация приватных антропометрических полей `GET /profile/{user_id}` и каталог тренеров (`coach-marketplace-discovery`).
- Новые эндпоинты в `plans-service` / `workouts-service` (достаточно существующих read-only маршрутов, проксируемых через `gateway`).

## Decisions

### 1. Хранение настройки и семантика (`DATA`, `COMPAT`)
- В `UserSettings` (`services/accounts-service/accounts_service/models.py`) добавляется колонка `training_data_public = Column(Boolean, nullable=False, server_default="true")`.
- Alembic-миграция (`revises: 20260427_rm_exp_tz`) добавляет колонку с `server_default=sa.text("true")`: все существующие пользователи автоматически получают `training_data_public = true` без даунтайма и без несовместимых изменений для старых клиентов.
- `SettingsResponse` всегда возвращает `training_data_public: bool`; `SettingsUpdateRequest` принимает опциональное `training_data_public: bool | None = None` (пропуск поля в `PATCH` сохраняет прежнее значение по `DATA-2`).

### 2. Единая fail-closed проверка приватности на Gateway (`ACCESS`, `READY`, `EXEC`)
- В `gateway/gateway_app/routes/analytics.py` вводится единый helper `_ensure_public_training_access(requester_uid: str | None, target_uid: str) -> None`:
  1. Если `not requester_uid` → `401`.
  2. Если `requester_uid == target_uid` → разрешено сразу без внешнего вызова `accounts-service` (`READY`: сбой `accounts-service` не блокирует владельца).
  3. Иначе вызывается `profile = await gateway_main._fetch_target_profile(target_uid)`:
     - При сетевой ошибке или `5xx` → `502`/`503` (fail-closed, `ACCESS-2`).
     - При `404`/`410` → пробрасывается `404`/`410`.
     - Проверяется `bool(profile.get("is_public", False))` и `bool((profile.get("settings") or {}).get("training_data_public", False))`. Если хотя бы одно `False` (или `settings` отсутствует в ответе) → `403 Forbidden` (`Training data is private`).
- Проверка `_ensure_public_training_access` выполняется **до** чтения `_PROFILE_CACHE` в `GET /api/v1/profile/aggregates`, поэтому кеш никогда не обходит отзыв видимости (`ACCESS-2`).
- При `PATCH /api/v1/profile/settings` и `PATCH /api/v1/profile/me` на gateway дополнительно вызывается `_invalidate_profile_cache_for_user(uid)` для очистки закешированных агрегатов.

### 3. Read-only маршруты и порядок роутинга (`ACCESS`, `EXEC`)
- В `gateway/gateway_app/routes/analytics.py` (строго **до** `GET /profile/{user_id}` либо с более специфичными путями) регистрируются только `GET`:
  - `GET /api/v1/profile/{user_id}/active-plan` → проксирует `GET {PLANS_SERVICE_URL}/plans/applied-plans/active` с `X-User-Id: user_id`.
  - `GET /api/v1/profile/{user_id}/workouts` → проксирует `GET {WORKOUTS_SERVICE_URL}/workouts/` с `X-User-Id: user_id` и query-параметрами (`applied_plan_id`, `status`, `limit`, `offset`).
  - `GET /api/v1/profile/{user_id}/workouts/{workout_id}` → проксирует `GET {WORKOUTS_SERVICE_URL}/workouts/{workout_id}` с `X-User-Id: user_id`.
- При ошибке upstream (`status_code >= 400` или `httpx.RequestError`) gateway возвращает соответствующий статус ошибки (`404`/`502`/`503`), не подменяя сбой пустым списком или `null` (`EXEC-2`).

### 4. Совместимость и выпуск (`COMPAT`)
- Порядок выпуска:
  1. Применить миграцию `accounts-service` (`training_data_public` со значением по умолчанию `true`).
  2. Выкатить `accounts-service`.
  3. Выкатить `gateway` (если `gateway` выкатится раньше `accounts-service`, отсутствие `training_data_public` в `settings` трактуется fail-closed как `False` для чужих запросов, поэтому сначала выкатывается `accounts-service`).
- Существующие клиенты Flutter не ломаются: старые клиенты игнорируют новое поле `training_data_public` в `settings`, а новые получают переключатель и публичные read-only экраны.

## Risks / Trade-offs

- **Дополнительный HTTP-вызов `gateway → accounts-service` на каждый кросс-пользовательский запрос:** приемлемо для текущей нагрузки и гарантирует мгновенный отзыв доступа при выключении `training_data_public`; при росте нагрузки можно добавить короткий TTL-кеш с явной инвалидацией при `PATCH /profile/settings`.
- **Порядок маршрутов в `analytics.py`:** `/profile/{user_id}/active-plan` и `/profile/{user_id}/workouts...` не конфликтуют с `/profile/{user_id}` (разное число сегментов), но для ясности регистрируем их рядом с `/profile/aggregates`, а `/profile/settings` переносим выше `/profile/{user_id}` чтобы устранить существующее перекрытие маршрута.
