# Design

## Context

Change реализует третий контур [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md): допуск тренеров, витринный каталог, связь с публичными планами автора и закрытие утечек в профилях (`accounts-service`, `plans-service`, `crm-service`, `gateway`).

## Goals / Non-Goals

**Goals:**
- Сделать `COACHING_ELIGIBILITY_THRESHOLD` конфигурируемым в `plans-service` и исправить `eligible` при отсутствии планов.
- Добавить read-only список публичных root-планов автора с `unique_adopters` в `plans-service`.
- Построить витринный каталог тренеров (`GET /users/coaches/catalog` → `GET /api/v1/coaches/catalog`) с поиском, фасетами и сглаженным Bayesian-ранжированием.
- Разделить публичную проекцию `GET /profile/{user_id}` (без автосоздания и без приватных полей/`stripe_connect_account_id`) и защищённый внутренний эндпоинт `GET /internal/profile/{user_id}/billing`.
- Перевести `GET/PATCH /api/v1/profile/me` на gateway на HTTP-прокси `accounts-service/profile/me`, чтобы владелец получал полный профиль.

**Non-Goals:**
- Отзывы и синхронизация рейтингов (`coach-reputation-and-reviews`).
- Квизы, обратный матчинг, инвайт-ссылки, изменение модели `CoachingEntitlement`.

## Decisions

### 1. Порог допуска и публичные планы автора (`plans-service`, `DATA`)
- В `plans-service/plans_service/routers/coach_eligibility.py`:
  - `get_coaching_eligibility_threshold()` читает `COACHING_ELIGIBILITY_THRESHOLD` из `os.getenv` / settings (default `0`, `int >= 0`).
  - При `not root_ids` или отсутствии `PlanAdopter`: `eligible = (0 >= threshold)`.
- Новый маршрут `GET /plans/adoption/authors/{author_user_id}/public-plans` (проксируется через существующий `/api/v1/plans/adoption{path:path}` на gateway!):
  - Возвращает `list` публичных root-планов (`CalendarPlan.user_id == author_user_id`, `CalendarPlan.id == CalendarPlan.root_plan_id`, `CalendarPlan.is_public.is_(True)`) с `id`, `name`, `duration_weeks`, `primary_goal`, `intended_experience_level`, `unique_adopters` (COUNT из `PlanAdopter` где `adopter_user_id != author_user_id`).

### 2. Условия публикации и нормализация (`accounts-service`, `DATA`, `EXEC`)
- В `CoachingProfileResponse` добавляем `average_rating: float | None = None`, `review_count: int = 0`, `rate_currency: str = "USD"`; убираем `stripe_connect_account_id` из публичного ответа (оставляя `billing_ready: bool`, вычисляемый как `bool(entity.stripe_connect_account_id)`).
- В `PATCH /profile/me/coaching`:
  - `specializations` и `languages` нормализуются (`strip().lower()`, дедупликация с сохранением порядка).
  - При переходе `enabled: True`:
    1. Проверяем `profile.is_public is True` (иначе `409 Conflict`).
    2. Проверяем заполненность карточки после применения текущих полей запроса: непустой `tagline`, непустые `specializations`, непустые `languages`, `rate_amount_minor > 0` (иначе `422 Unprocessable Entity`).
    3. Вызываем `plans-service` `/plans/adoption/coaching-eligibility/me`: при сетевом сбое → `502`, при `not eligible` → `409`.
  - При `enabled: False`: проверка `plans-service` и полей карточки не выполняется; сохранённые поля остаются.

### 3. Каталог тренеров, фасеты и ранжирование (`accounts-service`)
- Эндпоинт `GET /users/coaches/catalog` (на gateway: `GET /api/v1/coaches/catalog`):
  - Базовый фильтр: `UserProfile.deleted_at.is_(None)`, `UserProfile.is_public.is_(True)`, `UserCoachingProfile.enabled.is_(True)`, `UserCoachingProfile.rate_amount_minor > 0`.
  - Текстовый поиск `q`: регистронезависимый `ilike` (с экранированием `%`/`_`/`\`) по `display_name`, `tagline`, `description`.
  - Фильтры `specializations` и `languages`: регистронезависимое пересечение (нормализуем вход в lowercase).
  - Фильтры цены: `min_rate`, `max_rate` (minor units `USD`).
  - Формула сглаженного Bayesian-рейтинга:
    `bayesian = (v * R + m * C) / (v + m)`, где `m = 5`, `C = 4.2` (глобальный prior), `v = review_count`, `R = average_rating or 0.0`.
  - Сортировки:
    - `recommended` (по умолчанию): `bayesian + freshness_bonus + newcomer_boost` (где `freshness_bonus` до `+0.3` за активность в последние 14 дней, `newcomer_boost = +0.15` для тренеров с `review_count == 0`, чтобы новые тренеры не застревали внизу).
    - `rating`: `bayesian DESC, review_count DESC`.
    - `price_asc` / `price_desc`: `rate_amount_minor ASC/DESC`.
    - `last_active`: `last_active_at DESC NULLS LAST`.
  - Ответ `CoachCatalogResponse`: `items: list[CoachCatalogItem]`, `total: int`, `offset: int`, `limit: int`, `facets: dict[str, list[FacetItem]]` (`specializations`, `languages`).
- В `list_users` (`GET /users/all`): добавляем обязательный фильтр `UserProfile.is_public.is_(True)` и поле `tagline` в `UserSummaryResponse`.

### 4. Публичная проекция профиля и внутренний маршрут биллинга (`ACCESS`, `COMPAT`)
- `GET /profile/{user_id}` в `accounts-service`:
  - Читает `UserProfile` через `db.get(UserProfile, user_id)` **без** создания новой строки (`404` если отсутствует, `410` если `deleted_at IS NOT NULL`).
  - Возвращает `PublicProfileResponse`: `user_id`, `display_name`, `bio`, `photo_url`, `is_public`, `last_active_at`, `created_at`, `settings: PublicSettingsProjection(training_data_public=...)`, `coaching: PublicCoachingProfileResponse | None` (с `average_rating`, `review_count`, `rate_plan`, `rate_currency="USD"`, `billing_ready`, без `stripe_connect_account_id`).
  - Совместимость с `gateway` `_ensure_public_training_access`: поле `settings.training_data_public` сохраняется в `PublicProfileResponse`, поэтому `public-training-visibility` продолжает работать без изменений!
- Новый внутренний эндпоинт `GET /internal/profile/{user_id}/billing` в `accounts-service`:
  - Требует заголовок `X-Internal-Secret == settings.INTERNAL_GATEWAY_SECRET` (`403` при отсутствии/несовпадении).
  - Возвращает `{user_id, is_public, coaching: {enabled, rate_plan: {amount_minor}, rate_currency: "USD", stripe_connect_account_id}}`.
- `crm-service/crm_service/services/billing_service.py`: переключается с `GET /profile/{coach_id}` на `GET /internal/profile/{coach_id}/billing` с передачей `X-Internal-Secret` (`ACCESS-3`).
- `gateway/gateway_app/routes/analytics.py`: `GET /api/v1/profile/me` и `PATCH /api/v1/profile/me` проксируются по HTTP к `ACCOUNTS_SERVICE_URL/profile/me` (с инвалидацией `_PROFILE_CACHE` при `PATCH`), возвращая владельцу полный `ProfileResponse` (`coaching`, `coaching_eligibility`, `settings`, `bio`).

## Risks / Trade-offs

- **Переход `crm-service` на `GET /internal/profile/{coach_id}/billing`:** требует заданного `INTERNAL_GATEWAY_SECRET` в обоих сервисах (`crm-service` и `accounts-service`) — это уже стандарт для `internal_purge` и `messaging`.
- **Изменение схемы `GET /api/v1/profile/me` на gateway (с урезанного gRPC-словаря `{name, email, preferences}` на полный `ProfileResponse`):** Flutter-клиент получает `display_name`, `coaching`, `coaching_eligibility`, `settings`; при необходимости обратной совместимости в переходный период можно сверить потребителя Flutter.
