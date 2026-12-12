# Proposal

## Why

В рамках принятой модели внутреннего рынка тренеров ([DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md)) на этапе пред-коучингового общения (`чат`, `pending`, `accepted`) и после завершения связи (`ended`) тренер не имеет CRM-доступа к личным данным атлета, но пользователям и тренерам нужен публичный read-only просмотр тренировок и текущего активного плана при условии, что владелец не скрыл их в настройках приватности. Сейчас публично доступны только агрегаты `GET /api/v1/profile/aggregates`, а отдельной настройки скрытия тренировок и активного плана нет.

## What Changes

- В `accounts-service` добавляется настройка приватности `training_data_public` (`Boolean`, по умолчанию `true`) в `UserSettings`, доступная для чтения и изменения через `GET/PATCH /api/v1/profile/settings` и отражаемая в ответе `ProfileResponse.settings`.
- В `gateway` вводятся публичные **read-only** маршруты просмотра тренировочных данных другого пользователя:
  - `GET /api/v1/profile/{user_id}/active-plan` (текущий активный применённый план);
  - `GET /api/v1/profile/{user_id}/workouts` (список тренировок пользователя);
  - `GET /api/v1/profile/{user_id}/workouts/{workout_id}` (детали конкретной тренировки с упражнениями).
- Доступ чужому пользователю открыт только при одновременном выполнении: профиль не удалён, `is_public = true` и `settings.training_data_public = true` (fail-closed при сбое проверки приватности в `accounts-service`).
- Существующий маршрут `GET /api/v1/profile/aggregates?user_id=...` выравнивается с новой настройкой: при `training_data_public = false` чужой пользователь также получает `403`.
- Ни один из новых маршрутов не разрешает мутации и не изменяет привилегии `active` тренера в `crm-service` (который продолжает работать через `/api/v1/crm/coach/*` и `/api/v1/crm/analytics/*` независимо от настройки публичности).

### Границы и non-goals

- Вне scope этого change (вынесены в отдельные changes по [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md)):
  - разделение публичной/приватной проекции антропометрии `GET /profile/{user_id}` и каталог тренеров (`coach-marketplace-discovery`);
  - отзывы и синхронизация рейтингов (`coach-reputation-and-reviews`);
  - редактирование чужих тренировок и детальная CRM-аналитика (`coaching-relationships`, уже синхронизировано в main specs).

## Capabilities

### New Capabilities

- `public-training-visibility`: настройка приватности тренировочных данных и публичный read-only доступ к тренировкам, текущему активному плану и тренировочным агрегатам пользователя.

### Modified Capabilities

Нет.

## Impact

- **Область карты возможностей ([system-map.md](../../../docs/architecture/system-map.md)):** `IDENTITY / аккаунты и доступ`, `PLAN / шаблоны и применённые планы`, `WORKOUT / тренировки и сессии`, `CLIENT` (Flutter).
- **Затронутые сервисы и границы:**
  - `accounts-service`: модель `UserSettings`, Alembic-миграция (`20260427_rm_exp_tz → ...`), схемы `SettingsResponse`/`SettingsUpdateRequest`, роутер `profile.py`, тесты `accounts-service`.
  - `gateway`: `routes/analytics.py` (единый helper fail-closed проверки приватности + 3 read-only эндпоинта + выравнивание `/profile/aggregates`), `main.py` (инвалидация кеша агрегатов при изменении настроек приватности).
  - Прямые потребители: `plans-service` и `workouts-service` вызываются как read-only upstream через `gateway`; Flutter-клиент получает обратно совместимое поле `training_data_public` в `settings` и новые GET-эндпоинты.
- **Связанные решения и edge cases:**
  - [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), [ACCESS](../../../docs/decisions/DEC-20261112-access-contract.md), [EXEC](../../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DATA](../../../docs/decisions/DEC-20261112-data-semantics-contract.md), [READY](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [COMPAT](../../../docs/decisions/DEC-20261112-contract-compatibility.md).
  - Существующих записей `docs/edge-cases/` по этой области нет.
- **Применимость шести семейств контрактов:**
  - `ACCESS`: применимо — fail-closed проверка `is_public && training_data_public`, запрет мутаций, разделение владельца и запрашивающего, отсутствие обхода через кеш агрегатов.
  - `DATA`: применимо — явный серверный default `training_data_public = true`, пропуск поля в `PATCH /profile/settings` не сбрасывает значение.
  - `EXEC`: применимо — ошибка `accounts-service` / `plans-service` / `workouts-service` не маскируется под пустой план или пустой список тренировок.
  - `READY`: применимо — недоступность `accounts-service` блокирует чужой просмотр (`502`/`503`), но не мешает владельцу просматривать собственные данные.
  - `COMPAT`: применимо — добавление поля с `server_default="true"` в `user_settings` обратно совместимо для существующих клиентов и строк БД.
  - `EVENT`: не применимо — асинхронные потоки событий и проекции CDC не изменяются.
