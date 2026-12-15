# Design: Freemium + CoachPro + AISubscribe (IAP) и задел под будущий CoachPayoutLedger

## Контекст и решения

Дизайн реализует принятое решение [DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger](../../../docs/decisions/DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger.md) и сохраняет чистые интерфейсные швы для целевой Фазы 2 ([DEC-20261214-global-coaching-payments-architecture](../../../docs/decisions/DEC-20261214-global-coaching-payments-architecture.md)).

### Цели
1. Запустить глобальную монетизацию Фазы 1 (США, ЕС, Украина/СНГ, Средняя Азия) с выплатами Apple App Store / Google Play напрямую на украинский ФОП через `RevenueCat` webhook + локальный кэш в PostgreSQL.
2. Развести два доменных контура: **платформенные IAP-подписки пользователя** (`UserAppSubscription` в `accounts-service`) и **право конкретной пары тренер–атлет** (`CoachingEntitlement` в `crm-service`).
3. Снять временный гейтинг `stripe_connect_account_id` с витрины и заявок, открыв `Freemium` тренерам (до `3` активных атлетов бесплатно) и защитив AI-расходы `agent-service` месячными демо-квотами и подписками `AISubscribe` / `CoachPro`.
4. Сохранить в коде `crm-service` все контракты для будущего транзакционного `CoachPayoutLedger` (`CoachingEntitlement`, статус `accepted`, `BillingProviderAdapter`, новый протокол `SettlementLedgerHook`).

---

## Архитектура и модель данных

### 1. Платформенные подписки в `accounts-service` (`app-subscriptions-iap`)

#### Новые таблицы (Alembic-миграция в `accounts-service`)
1. `user_app_subscriptions`:
   - `id` (PK), `user_id` (`VARCHAR`, indexed), `product_tier` (`coach_pro` | `ai_subscribe`), `provider` (`revenuecat_apple` | `revenuecat_google` | `revenuecat_stripe` | `manual_grant`), `external_subscription_id` (`VARCHAR`, nullable), `external_app_user_id` (`VARCHAR`, nullable), `status` (`active` | `grace_period` | `canceled_at_period_end` | `expired` | `revoked`), `current_period_start` (`TIMESTAMPTZ`), `current_period_end` (`TIMESTAMPTZ`), `grace_period_expires_at` (`TIMESTAMPTZ`, nullable), `last_event_timestamp_ms` (`BIGINT`, для защиты от out-of-order событий), `updated_at` (`TIMESTAMPTZ`).
   - `UniqueConstraint("user_id", "product_tier")` — у пользователя хранится одно актуальное состояние на каждый тир (`coach_pro`, `ai_subscribe`).
2. `app_subscription_events` (идемпотентный журнал webhook-событий):
   - `id` (PK), `provider` (`VARCHAR`), `provider_event_id` (`VARCHAR`), `user_id` (`VARCHAR`, nullable), `event_type` (`VARCHAR`), `event_timestamp_ms` (`BIGINT`), `outcome` (`processed` | `ignored_stale` | `ignored_unmapped`), `payload_json` (`JSONB`), `processed_at` (`TIMESTAMPTZ`).
   - `UniqueConstraint("provider", "provider_event_id")`.

#### Порт `AppSubscriptionProviderAdapter` и первый адаптер `RevenueCatWebhookAdapter`
- Порт `AppSubscriptionProviderAdapter` переводит сырой HTTP-запрос провайдера в каноническую структуру `NormalizedSubscriptionEvent(provider, provider_event_id, user_id, product_tier, canonical_status, event_timestamp_ms, period_start, period_end, grace_period_expires_at, external_subscription_id)`.
- `RevenueCatWebhookAdapter`:
  - Проверяет заголовок `Authorization` constant-time сравнением с `settings.REVENUECAT_WEBHOOK_AUTH_SECRET` (при пустом секрете возвращает `503` по контракту `READY`; при несовпадении — `401`/`403`).
  - Маппит `entitlement_ids` / `product_id` в `coach_pro` или `ai_subscribe` через конфиг (`REVENUECAT_COACH_PRO_ENTITLEMENT`, `REVENUECAT_AI_SUBSCRIBE_ENTITLEMENT`).
  - Маппит типы событий `INITIAL_PURCHASE` / `RENEWAL` / `UNCANCELLATION` / `PRODUCT_CHANGE` → `active`; `CANCELLATION` → `canceled_at_period_end`; `BILLING_ISSUE` → `grace_period`; `EXPIRATION` → `expired`; `REFUND` / `SUBSCRIPTION_PAUSED` → `revoked` / `expired`.
  - Обрабатывает **`TRANSFER`** (`transferred_from` / `transferred_to` при `Restore Purchases` под другим аккаунтом — даже если `app_user_id == null`: отзывает локальные права у `transferred_from` и синхронизирует/активирует у `transferred_to`) и **`TEST`** (возвращает `200`, фиксируя `outcome = "ignored_unmapped"`).
  - **Контракт идентичности клиента:** мобильный клиент обязан вызывать `Purchases.logIn(firebaseUid)` при входе в Firebase, чтобы `app_user_id` в RevenueCat совпадал с `user_id` платформы (события с анонимным `$RCAnonymousID:...` логируются как `ignored_unmapped`).
  - В будущем подключение прямого `AppleAppStoreV2Adapter`, `GooglePlayRtdnAdapter` или `PaddleWebAdapter` сводится к добавлению нового класса-реализации `AppSubscriptionProviderAdapter` без правки доменного сервиса.

#### API и вычисление `EntitlementSnapshot`
- Публичный пользовательский маршрут (через `gateway` с JWT): `GET /api/v1/subscriptions/me` → возвращает активные подписки пользователя и вычисленный `EntitlementSnapshot`:
  ```json
  {
    "coach_plan": "free | coach_pro",
    "max_active_athletes": 3,
    "ai_plan": "free | ai_subscribe | coach_pro",
    "has_unlimited_ai": false,
    "free_ai_limits": {
      "chat_messages_per_month": 10,
      "plan_generations_per_month": 1,
      "mass_edits_per_month": 3,
      "avatars_per_month": 1
    },
    "subscriptions": []
  }
  ```
- Пользовательский маршрут мгновенной синхронизации (через `gateway` с JWT и rate limit): `POST /api/v1/subscriptions/sync` → вызывается клиентом сразу после `Purchases.purchasePackage()` / `Restore Purchases`, чтобы не ждать 5–40с лаг webhook-а; `accounts-service` делает один серверный `GET https://api.revenuecat.com/v1/subscribers/{user_id}` с ключом `REVENUECAT_SECRET_API_KEY` (при отсутствии ключа — `503`), обновляет `user_app_subscriptions` и возвращает свежий `EntitlementSnapshot`.
- Внутренний маршрут (защищённый `X-Internal-Secret`): `GET /internal/subscriptions/{user_id}/entitlements` → тот же `EntitlementSnapshot` для `crm-service` и `agent-service`.
- Публичный webhook-маршрут (проходит через Nginx `/api/v1/` и `gateway` `_PUBLIC_PATHS` в `gateway/gateway_app/main.py` **до** проверки Firebase JWT, с пробросом оригинального заголовка `Authorization` без модификации): `POST /api/v1/subscriptions/webhooks/revenuecat`.
- В `accounts-service` при `POST /internal/users/{user_id}/purge` локальные строки `user_app_subscriptions` переводятся в `revoked`, `external_app_user_id` / `external_subscription_id` обнуляются в транзакции purge.

---

### 2. Витрина, активация слота, мягкая заморозка и задел под Леджер (`accounts-service` + `crm-service`)

#### Разблокировка витрины и прямая ссылка тренера (`accounts-service`)
- В `services/accounts-service/accounts_service/services/users_service.py` убираем фильтр `stripe_connect_account_id IS NOT NULL` из `search_coaches_catalog` и `list_users(coach=True)`: опубликованный тренер (`is_public = true`, `is_deleted = false`, `coaching.enabled = true`, `rate_amount_minor > 0`) сразу виден в каталоге на `Freemium`.
- В ответе профиля владельца поле `billing_ready` сохраняется для обратной совместимости (`COMPAT`) со старым Flutter-клиентом (возвращает `true` для `off_platform`-режима, чтобы старые клиенты не блокировали публикацию).
- В сериализации блока `coaching` (`GET /api/v1/profile/me` и `GET /api/v1/profile/{user_id}`) добавляется вычисляемое поле `share_url`: если `is_public = true`, `is_deleted = false` и `coaching.enabled = true`, возвращается `f"{settings.PUBLIC_APP_BASE_URL.rstrip('/')}/coaches/{user_id}"` (иначе `None`), без создания новых таблиц БД. Переход по ссылке открывает публичную карточку тренера и стандартный флоу `direct-чат` / `POST /crm/relationships/`.

#### Активация `off_platform` связи и квота слотов (`crm-service`)
- В `CoachAthleteLink` добавляются (или используются существующие с миграцией):
  - `settlement_mode` (`off_platform` по умолчанию в Фазе 1 | `platform_managed` для Фазы 2).
  - `activated_at` (`TIMESTAMPTZ`, nullable — фиксируется в момент первого перехода связи в `active` и используется для детерминированного выбора бесплатных слотов при мягкой заморозке и для расчёта стажа отзывов).
- При `POST /crm/relationships/` убираем проверку `stripe_connect_account_id` (`billing_ready`), оставляя проверку `coaching.enabled = true`.
- При активации `off_platform`-связи тренером (`pending → active` или `accepted → active`):
  1. Сервис запрашивает `EntitlementSnapshot` тренера у `accounts-service` (`GET /internal/subscriptions/{coach_id}/entitlements` с `X-Internal-Secret`; при сбое — fail-closed `503`).
  2. В начале транзакции PostgreSQL берётся транзакционная advisory-блокировка по тренеру `SELECT pg_advisory_xact_lock(74101, hashtext(:coach_id))` (в отличие от `SELECT ... FOR UPDATE`, она надёжно сериализует параллельные активации даже при `0` существующих активных строк), после чего выполняется подсчёт текущих `active`-связей тренера.
  3. Если `max_active_athletes is not None` и `active_count >= max_active_athletes`, возвращается `409` с телом `{"detail": "Coach active athlete limit reached", "error_code": "COACH_ATHLETE_LIMIT_REACHED", "max_active_athletes": 3}`.
  4. Иначе атомарно переводятся `link.status = "active"`, `link.activated_at = now_utc`, создаётся `CoachingEntitlement(provider="off_platform", status="active", current_period_start=now_utc, current_period_end=None, amount_minor=rate_snapshot, currency="USD")` и вызывается `ledger_hook.on_entitlement_activated(...)` (`NoOpLedgerHook` в Фазе 1).
- **Обязательное обновление проверок бессрочного `off_platform`-entitlement (`entitlement_service.py`):** в `has_active_entitlement_for_link()` и `get_subscription_status_for_link()` для `ent.provider == "off_platform"` и `ent.status == "active"` значение `eff_end is None` (`current_period_end IS NULL`) считается **активным правом** до перевода связи в `ended` (а для транзакционных провайдеров сохраняется прежнее строгое условие `eff_end is not None and eff_end > current`). В `expire_stale_links()` условие `eff_end is not None and eff_end <= current` уже безопасно пропускает `eff_end is None`.

#### Мягкая read-only заморозка CRM при истечении `CoachPro`
- Функция `assert_coach_crm_access(db, coach_id, athlete_id)` в `crm-service`:
  1. Проверяет `link.status == "active"` и действующий `CoachingEntitlement`.
  2. Запрашивает `EntitlementSnapshot` тренера (с коротким in-memory TTL-кэшем, напр. `30s`, и fail-closed `503` при отсутствии кэша и недоступности `accounts-service`).
  3. Если `coach_plan == "coach_pro"` (`max_active_athletes is None`) — доступ разрешён ко всем активным связям.
  4. Если `coach_plan == "free"` (`max_active_athletes = 3`) — определяется упорядоченный список активных `link.id` тренера по `(activated_at ASC, id ASC)`. Если текущий `link.id` входит в первые `max_active_athletes`, доступ разрешён; иначе возвращается `403` с `error_code = "COACH_PRO_REQUIRED"` (а портфельная аналитика возвращает `frozen: true` или исключает замороженные слоты из платных агрегатов без удаления данных).
  5. Атлет и `messaging-service` не зависят от `CoachPro` тренера: тренировки атлета и direct-чат продолжают работать без ограничений.

#### Антифрод отзывов (`reviews_service.py`)
- `_has_review_eligibility_for_pair(db, coach_id, athlete_id)`:
  - Если у пары есть `CoachingEntitlement` с `provider != "off_platform"` и `current_period_start IS NOT NULL` → право на отзыв есть сразу (совместимость с Фазой 2).
  - Если у пары только `provider == "off_platform"` → суммируется реальная длительность активного ведения (`(ended_at or now_utc) - activated_at`) по связям пары; право открывается только при `total_active_days >= settings.MIN_OFF_PLATFORM_REVIEW_DAYS` (по умолчанию `14`).

#### Архитектурные швы под будущий `CoachPayoutLedger` (Фаза 2)
- В `services/crm-service/crm_service/services/entitlement_service.py` сохраняется `BillingProviderAdapter` и вводится протокол:
  ```python
  class SettlementLedgerHook(Protocol):
      def on_entitlement_activated(
          self, db: Session, entitlement: CoachingEntitlement, *, event_id: str | None = None
      ) -> None: ...
      def on_entitlement_renewed(
          self, db: Session, entitlement: CoachingEntitlement, *, event_id: str | None = None
      ) -> None: ...
      def on_entitlement_revoked(
          self, db: Session, entitlement: CoachingEntitlement, *, event_id: str | None = None
      ) -> None: ...
  ```
- В Фазе 1 внедряется `NoOpLedgerHook`. В Фазе 2 ([DEC-20261214](../../../docs/decisions/DEC-20261214-global-coaching-payments-architecture.md)) сюда подключается `CoachPayoutLedgerHook` (запись `credit`/`reversal` проводок в той же транзакции БД), а режим `settlement_mode = "platform_managed"` использует уже сохранённый статус `accepted` и `BillingProviderAdapter`.
- В `services/crm-service/crm_service/routers/internal_purge.py` перед переводом активных связей в `ended` добавляется отмена активных серверных подписок для `provider != "off_platform"` через `cancel_active_subscriptions_for_link`.

---

### 3. Контроль AI-квот в `agent-service` (`ai-usage-quotas`)

#### Новая таблица (Alembic-миграция в `agent-service`)
- `ai_usage_counters`:
  - `id` (PK), `user_id` (`VARCHAR`), `feature` (`chat` | `plan_generation` | `mass_edit` | `avatar_generation`), `period_month` (`VARCHAR(7)`, формат `YYYY-MM` в UTC), `used_count` (`INTEGER`, default `0`), `updated_at` (`TIMESTAMPTZ`).
  - `UniqueConstraint("user_id", "feature", "period_month")`.

#### Единая точка проверки `QuotaService.check_and_consume(user_id, feature)`
- Вызывается в `agent-service` строго по доверенному `user_id` из заголовка `X-User-Id` (из `gateway`), никогда из payload/WS-контекста, и **только перед LLM / image-инференсом**:
  1. Запрашивает `EntitlementSnapshot` из `accounts-service` (`/internal/subscriptions/{user_id}/entitlements` с `X-Internal-Secret`, короткий кэш `30s`, при недоступности без кэша — fail-closed `503` / WS `SUBSCRIPTION_CHECK_UNAVAILABLE`).
  2. Определяет месячный лимит `effective_limit`: для `Freemium` — `FREE_AI_*_PER_MONTH`, для `AISubscribe` / `CoachPro` — высокий защитный потолок `PAID_AI_FAIR_USE_*_PER_MONTH` (например, `100` аватаров/мес, чтобы скомпрометированный токен не сжёг бюджет HuggingFace SDXL).
  3. Атомарно выполняет `INSERT ... ON CONFLICT DO UPDATE SET used_count = used_count + 1 WHERE used_count < :effective_limit` в PostgreSQL (счётчик ведётся для **всех** тарифов, давая аналитику потребления). Если `rowcount == 0`: для `Freemium` возвращается `402` (`AI_QUOTA_EXCEEDED`), для платного тарифа — `429` (`AI_FAIR_USE_LIMIT_EXCEEDED`), а для WebSocket — структурированное событие ошибки до вызова LLM / HuggingFace.
- **Бесплатные без-LLM операции (не вызывают `QuotaService`):** `POST /avatars/apply`, `GET /avatars/{uid}.png`, `GET /training-plans/tasks/{task_id}`, детерминированное применение уже сгенерированного диффа/сдвига `WS mass_edit_apply` и `WS schedule_shift_apply` (квота `mass_edit` списывается исключительно на LLM-шаге генерации превью/диффа), а также WS `ping`/`context`.

---

## Соответствие шести семействам контрактов (`DEC-20261112-*`)

- **ACCESS:** `X-User-Id` определяет владельца квот и подписок; внутренние маршруты `/internal/subscriptions/*` защищены `X-Internal-Secret`; атлет не может самоактивировать связь; тренерские AI-тулы проверяют и AI-право, и незамороженный CRM-доступ через `crm-service`.
- **EXEC:** Активация слота и создание `CoachingEntitlement` атомарны в PostgreSQL под `pg_advisory_xact_lock(74101, hashtext(coach_id))` (сериализует параллельные активации даже при `0` активных строк); списание AI-квоты атомарно через условный `UPSERT`; `internal_purge` отменяет серверные подписки `BillingProviderAdapter` до фиксации `ended`.
- **DATA:** Все временные метки в UTC (`TIMESTAMPTZ`); для `provider == "off_platform"` `current_period_end IS NULL` трактуется как бессрочно активное право; счётчики AI строго целочисленные по `YYYY-MM` (UTC); `activated_at` фиксируется один раз при активации связи и определяет порядок бесплатных слотов и стаж для отзывов.
- **EVENT:** `RevenueCat` webhook (`POST /api/v1/subscriptions/webhooks/revenuecat` в `_PUBLIC_PATHS`) проверяет `Authorization`, дедуплицирует по `(provider, provider_event_id)`, обрабатывает `TRANSFER`/`TEST` и игнорирует события с `event_timestamp_ms < last_event_timestamp_ms` (без отката `expired`/`revoked` в `active`); `POST /api/v1/subscriptions/sync` устраняет лаг webhook-а после покупки.
- **READY:** Отсутствие `REVENUECAT_WEBHOOK_AUTH_SECRET` / `REVENUECAT_SECRET_API_KEY` возвращает `503` на webhook/sync; недоступность `accounts-service` при проверке прав работает fail-closed (`503`) для платных операций и активации слотов, не ломая бесплатные операции чтения, `mass_edit_apply`, `GET /avatars/{uid}.png` и direct-чаты.
- **COMPAT:** Существующие `active`-связи, маршруты профиля, `billing_ready`, `CoachingEntitlement` и `StripeBillingAdapter` сохраняются на бэкенде, однако **в старом Flutter-клиенте у тренера нет кнопки перевода связи в `active`, а у атлета в `accepted` показана кнопка Stripe `Subscribe`** (`my_coaches_screen.dart`). Поэтому переключение новых связей на `off_platform` в production и подача билда в App Store (Guideline `3.1.1`) требуют **синхронного релиза Flutter-клиента** (`workoutapp_clients`: кнопка активации у тренера, скрытие Stripe Checkout / Stripe Connect для `off_platform`, `purchases_flutter` + `Purchases.logIn(firebaseUid)` + `Restore Purchases`). Порядок выпуска: (1) миграции и деплой `accounts-service` + `gateway`, (2) деплой `crm-service` и `agent-service`, (3) синхронный релиз Flutter-клиента с переключением `DEFAULT_SETTLEMENT_MODE=off_platform` до сабмита в App Store.
