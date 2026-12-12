# Proposal

## Why

В текущем коде витрины тренеров (`accounts-service` + `plans-service` + `gateway`) сохраняются продуктовые и security-разрывы: `coach_eligibility.py` возвращает `eligible=True` при отсутствии планов, каталог `GET /users/all` не фильтрует `is_public`, не поддерживает текстовый поиск, фасеты и сглаженное ранжирование, `GET /profile/{user_id}` создаёт пустые профили для несуществующих ID и раскрывает чужие приватные поля (`bodyweight_kg`, `age`, `sex`, `settings`, `stripe_connect_account_id`), а `GET /api/v1/profile/me` на gateway через gRPC отрезает поля `coaching` и `coaching_eligibility`.

## What Changes

- В `plans-service` порог `COACHING_ELIGIBILITY_THRESHOLD` выносится в конфигурацию (дефолт `0`), исправляется вычисление `eligible = (0 >= threshold)` при отсутствии планов/adopters, и добавляется read-only эндпоинт публичных root-планов автора с числом `unique_adopters` для карточки тренера.
- В `accounts-service` вводятся условия готовности публикации тренера (`enabled=true` требует `is_public=true`, пройденного eligibility, заполненной минимальной карточки и `rate_amount_minor > 0` в `USD`), нормализация списков специализаций/языков и добавляется `average_rating`/`review_count`/`rate_currency` в ответ коучингового профиля.
- Добавляется витринный каталог тренеров `GET /api/v1/coaches/catalog` (текстовый поиск, `total`, фасеты специализаций и языков, фильтр цены в `USD`, сортировки `recommended` со сглаженным Bayesian-рейтингом + свежестью активности + бустом новичкам, `rating`, `price_asc`, `price_desc`, `last_active`), а в `GET /api/v1/users/all` добавляется обязательный фильтр `is_public = true` и поле `tagline`.
- **BREAKING** `GET /profile/{user_id}` переводится на публичную проекцию без автосоздания записи для несуществующего ID (`404`), без раскрытия чужой антропометрии и без `stripe_connect_account_id`; для внутреннего чтения платёжных реквизитов тренера `crm-service` добавляется защищённый `X-Internal-Secret` эндпоинт `GET /internal/profile/{user_id}/billing`.
- На `gateway` маршруты `GET /api/v1/profile/me` и `PATCH /api/v1/profile/me` переводятся с урезанного gRPC-ответа на полный HTTP-прокси `accounts-service/profile/me` (возвращают `coaching`, `coaching_eligibility`, `settings`, `bio`).

### Границы и non-goals

- Вне scope этого change:
  - жизненный цикл связей и подписок (`coaching-relationships`, `coaching-entitlements` — уже в main specs);
  - публичный просмотр тренировок и активного плана (`public-training-visibility` — уже в main specs);
  - правила отзывов и защищённая синхронизация агрегатов рейтинга (`coach-reputation-and-reviews` — следующий change);
  - квизы и обратный матчинг (исключены по [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md)).

## Capabilities

### New Capabilities

- `coach-marketplace-discovery`: допуск тренеров через `PlanAdopter`, условия публикации витрины, каталог/поиск/фасеты/ранжирование, связь карточки с публичными планами автора и разделение публичной и приватной проекции профиля.

### Modified Capabilities

Нет.

## Impact

- **Область карты возможностей ([system-map.md](../../../docs/architecture/system-map.md)):** `IDENTITY / аккаунты и доступ`, `COACHING / CRM`, `PLAN`, `CLIENT` (Flutter).
- **Затронутые сервисы и границы:**
  - `plans-service`: `routers/coach_eligibility.py`, `config.py`, `schemas/calendar_plan.py`.
  - `accounts-service`: `models.py`/`schemas.py`, `routers/profile.py`, `routers/users.py`, `services/profile_service.py`, `services/users_service.py`, тесты `accounts-service`.
  - `crm-service`: `billing_service.py` (переход на защищённый `GET /internal/profile/{coach_id}/billing` для чтения payout-реквизитов).
  - `gateway`: `routes/analytics.py` (`GET/PATCH /api/v1/profile/me` на HTTP, новый прокси `GET /api/v1/coaches/catalog`, совместимость `_ensure_public_training_access` с `PublicProfileResponse.training_data_public`).
- **Связанные решения:** [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), [ACCESS](../../../docs/decisions/DEC-20261112-access-contract.md), [EXEC](../../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DATA](../../../docs/decisions/DEC-20261112-data-semantics-contract.md), [READY](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [COMPAT](../../../docs/decisions/DEC-20261112-contract-compatibility.md).
- **Применимость шести семейств контрактов:**
  - `ACCESS`: применимо — закрытие утечки приватных полей и `stripe_connect_account_id` в `GET /profile/{user_id}`, защита `/internal/profile/{user_id}/billing` секретом `X-Internal-Secret`, фильтрация `is_public=true` в каталоге.
  - `DATA`: применимо — единый источник истины `PlanAdopter` в `plans-service`, явная валюта `USD`, нормализация специализаций/языков, формула сглаженного Bayesian-рейтинга.
  - `EXEC`: применимо — отказ `plans-service` при публикации профиля тренера возвращает явную ошибку (`502`/`503`) без включения `enabled`.
  - `READY`: применимо — явные ошибки конфигурации/зависимостей при проверке допуска и чтении публичных планов.
  - `COMPAT`: применимо — согласование `PublicProfileResponse` с `_ensure_public_training_access` на gateway и `crm-service`; расширение ответа `GET /api/v1/profile/me`.
  - `EVENT`: не применимо — асинхронная доставка событий и CDC не затрагиваются (синхронизация рейтинга вынесена в `coach-reputation-and-reviews`).
