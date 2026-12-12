# Design

## Context

Change реализует первый из четырёх контуров принятой модели внутреннего рынка тренеров ([DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md)): жизненный цикл связи тренер–спортсмен, платёжно-агностичную месячную подписку, единый direct-чат и закрытие нарушений `ACCESS` и `READY` в `crm-service`.

Текущие наблюдаемые ограничения кода:
- `CoachAthleteLink` имеет `UniqueConstraint("coach_id", "athlete_id")`, допускает одностороннее создание `active` тренером и произвольный `PATCH status` любым участником.
- `CoachAthletePayment` жёстко привязан к разовому Stripe Checkout (`mode="payment"`), обрабатывает только `checkout.session.completed`, при повторной оплате ставит `now + 30d`.
- `analytics_service.get_coach_athletes_analytics` читает все линки тренера без проверки статуса и оплаты; `get_athlete_detailed_analytics` проверяет только `status == "active"`.
- `messaging-service/channels.py` создаёт новый direct-канал при каждом `POST /messaging/channels`, не дедуплицируя существующий чат пары.
- `crm-service/database.py` и `config.py` используют fallback `sqlite+aiosqlite:///:memory:`.

## Goals / Non-Goals

**Goals:**
- Зафиксировать и гарантировать на уровне PostgreSQL кардинальность `1:N` (у атлета ≤ 1 живой связи в `pending`/`accepted`/`active`; у тренера без лимита) и разрешить повторный найм после завершения.
- Закрыть все обходы прав доступа в `relationships`, `coach_planning`, `analytics` и AI-инструментах тренера (`ACCESS`).
- Отделить доменную сущность `CoachingEntitlement` от конкретного платёжного шлюза, переведя текущую интеграцию Stripe в адаптер и обеспечив переносимость на Apple App Store / Google Play IAP.
- Сделать direct-чат между атлетом и тренером единым (свободный чат до запроса → тот же канал после активации).
- Убрать in-memory SQLite fallback в `crm-service` (`READY`).

**Non-Goals:**
- Каталог, поиск, порог `PlanAdopter`, публичная проекция `GET /profile/{user_id}` (`coach-marketplace-discovery`).
- Публичный read-only просмотр тренировок и активного плана (`public-training-visibility`).
- Новые правила отзывов и синхронизация рейтингов (`coach-reputation-and-reviews`).
- Интеграция реального StoreKit / Play Billing SDK (добавляется только доменный порт и адаптерный контракт).

## Decisions

### 1. Схема данных и инварианты (`DATA`)
- **Статусы `CoachAthleteLink`:** `pending`, `accepted`, `active`, `declined`, `cancelled`, `expired`, `ended`. Статус `paused` удаляется.
  - Добавляем поля `accepted_at` (`DateTime(timezone=True)`), `expires_at` (`DateTime(timezone=True)` — заполняется на `pending` и `accepted` для явного TTL).
  - Убираем `UniqueConstraint("coach_id", "athlete_id", name="uq_coach_athlete_pair")`.
  - Добавляем частичный уникальный индекс PostgreSQL:
    `CREATE UNIQUE INDEX uq_one_live_link_per_athlete ON coach_athlete_links (athlete_id) WHERE status IN ('pending', 'accepted', 'active');`
  - При повторном найме создаётся новая строка `CoachAthleteLink`, а прежние терминальные записи сохраняются как история.
- **Новая таблица `coaching_entitlements`** (единый источник истины о праве на коучинг):
  - `id` (PK), `link_id` (FK → `coach_athlete_links.id`), `coach_id`, `athlete_id`.
  - `provider`: `stripe` | `apple_iap` | `google_play` | `manual`.
  - `external_subscription_id` (nullable, unique per provider when set), `external_checkout_id` (nullable, unique per provider when set).
  - `status`: `pending` | `active` | `grace_period` | `canceled_at_period_end` | `expired` | `revoked`.
  - `amount_minor` (`Integer`, > 0), `currency` (`String(3)`, фиксировано `"USD"` для этого change, в верхнем регистре по ISO-4217; на уровне Stripe-адаптера конвертируется в lowercase `"usd"`).
  - `current_period_start`, `current_period_end`, `grace_until`, `cancel_at_period_end` (`Boolean`), `last_provider_event_at` (`DateTime(timezone=True)`).
  - `created_at`, `updated_at`.
- **Таблица дедупликации событий `billing_provider_events`** (`EVENT-1`):
  - `id` (PK), `provider` (`String(32)`), `external_event_id` (`String(255)`), `event_type` (`String(128)`), `entitlement_id` (nullable), `status` (`processed` | `ignored_out_of_order` | `failed`), `occurred_at`, `processed_at`.
  - `UNIQUE (provider, external_event_id)`.
- Существующая таблица `coach_athlete_payments` остаётся read-only/legacy либо мигрируется в `coaching_entitlements` (активные успешные платежи переносятся миграцией, чтобы не прервать действующих пользователей).

### 2. Машина состояний и права доступа (`ACCESS`)
Инициатор всегда берётся из доверенного заголовка `X-User-Id` (`gateway`), а владелец тренировочных данных — `link.athlete_id`.

| Действие | Кто может вызвать | Допустимое исходное состояние | Итог |
| --- | --- | --- | --- |
| Создать запрос (`POST /crm/relationships/`) | Только `athlete` (`acting_user_id != coach_id`) | У атлета нет связей в `pending`/`accepted`/`active`; `coach.coaching.enabled == True` | `pending`, `expires_at = now + PENDING_TTL` (по умолч. 7 дн.) |
| Принять запрос | Только `link.coach_id` | `pending` (не истёк) | `accepted`, `accepted_at = now`, `expires_at = now + ACCEPTED_TTL` (по умолч. 72 ч.) |
| Отклонить запрос | Только `link.coach_id` | `pending` | `declined`, `ended_at = now` |
| Отменить до оплаты | `link.athlete_id` (из `pending` или `accepted`); `link.coach_id` (из `accepted`) | `pending` / `accepted` | `cancelled`, `ended_at = now` |
| Перевести в `active` | **Только** доменный сервис `entitlements` после подтверждения оплаты | `accepted` (не истёк) | `active`, `expires_at = None` |
| Завершить активную связь | `link.athlete_id`, `link.coach_id` либо доменный сервис `entitlements` (истечение / `revoked`) | `active` | `ended`, `ended_at = now`, `ended_reason` |

- **Единый helper проверки доступа `_ensure_active_entitled_link(db, coach_id, athlete_id)`** используется во всех точках:
  - `coach_planning_service` (чтение и редактирование тренировок/упражнений; назначение/замена календарного плана целиком не предоставляется);
  - `analytics_service.get_athlete_detailed_analytics` (для `current_user_id != athlete_id`);
  - `analytics_service.get_coach_athletes_analytics` и `get_coach_summary_analytics` — выборка фильтруется строго по `link.status == 'active'` и наличию действующего `CoachingEntitlement` (`status IN ('active', 'canceled_at_period_end', 'grace_period')` и `effective_end > now`, где `effective_end = grace_until` для `grace_period`, иначе `current_period_end`).
  - AI-инструменты `analyze_athlete_history` и `analyze_coach_athletes_portfolio` в `agent-service` ходят в те же CRM-эндпоинты с `X-User-Id` тренера и автоматически подчиняются этой политике без расширения прав (`ACCESS-2`).
- **Ленивая + фоновая обработка истечений (`expired` / `ended`):**
  - При любом чтении/переходе/проверке доступа просроченные `pending`/`accepted` (где `expires_at <= now`) и истёкшие `active` подписки (где `effective_end <= now`) рассматриваются как недействительные немедленно (отзыв доступа без задержки на cron), а фоновый reconcile-метод периодически фиксирует их терминальные статусы в БД.

### 3. Платёжный адаптер, атомарность и обработка событий (`EXEC`, `EVENT`)
- **Адаптерный порт `BillingProviderAdapter`:**
  - Доменный слой `entitlement_service` принимает нормализованные команды `BillingDomainEvent` (`payment_succeeded`, `subscription_renewed`, `renewal_failed`, `cancel_scheduled`, `subscription_expired`, `payment_revoked`).
  - `StripeBillingAdapter` (первая реализация): создаёт Stripe Checkout в `mode="subscription"` (ежемесячный интервал, `currency="usd"`, `application_fee_percent`), верифицирует подпись `Stripe-Signature` и транслирует `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`, `customer.subscription.updated`, `customer.subscription.deleted`, `charge.refunded`, `charge.dispute.created` в `BillingDomainEvent`.
  - В будущем `AppleIAPAdapter` / `GooglePlayAdapter` реализуют тот же `BillingDomainEvent` без изменения таблиц `coach_athlete_links`, `coaching_entitlements` и проверок `ACCESS`.
- **Политика атомарности и отказов (`EXEC`):**
  - Запись `billing_provider_events` + обновление `coaching_entitlements` + перевод `coach_athlete_links` (`accepted → active` или `active → ended`) выполняются в **одной транзакции PostgreSQL** с блокировкой строки `SELECT ... FOR UPDATE` по `link_id`.
  - Привязка direct-канала в `messaging-service` — вторичный эффект после commit: если `messaging-service` временно недоступен, оплата и активация **не откатываются**; отсутствие `channel_id` логируется и лениво допривязывается при следующем чтении/вызове или ретрае, без ложного возврата ошибки провайдеру webhook.
  - Если при создании запроса `accounts-service` недоступен или вернул ошибку, возвращается `502`/`503` и строка `CoachAthleteLink` не создаётся (`EXEC-2`).
- **Порядок и идемпотентность (`EVENT`):**
  - Повторный `external_event_id` перехватывается уникальным индексом `billing_provider_events` и возвращает `200 OK` без повторного эффекта (`EVENT-1`).
  - Запоздавшее событие (`occurred_at < entitlement.last_provider_event_at` или событие `payment_succeeded` для уже `revoked`/`ended` связи) записывается как `ignored_out_of_order` и не откатывает состояние.
  - Для продления `current_period_end`: используется `provider_period_end`, если провайдер его передал, иначе `max(current_period_end, now) + 30 days`.

### 4. Единый direct-чат (`messaging-service`)
- В `POST /messaging/channels` для `type == "direct"` (2 участника):
  - Вычисляем канонический ключ пары `direct_pair_key = ":".join(sorted([str(u1), str(u2)]))` (новая nullable колонка `direct_pair_key` с `UNIQUE INDEX WHERE type = 'direct' AND direct_pair_key IS NOT NULL`).
  - При вызове `POST /messaging/channels` с `type="direct"` сначала ищем/создаём по `direct_pair_key` (с обработкой `IntegrityError` при гонке): если канал уже существует, возвращаем его (`200 OK` или `201` совместимо; при передаче `context_resource` для `coach_athlete_link` мягко обогащаем `metadata`/`context_resource`, не ломая существующий диалог).
  - Это гарантирует, что пред-коучинговый чат атлета с тренером и чат активной связи — один и тот же `channel_id`.

### 5. Готовность и отказ от SQLite (`READY`)
- В `crm-service/config.py` и `database.py` удаляется дефолт и fallback на `sqlite+aiosqlite:///:memory:`. При отсутствии PostgreSQL URL (`postgresql://` / `postgresql+asyncpg://`) приложение завершает старт явной ошибкой конфигурации (`RuntimeError`), в соответствии с [DEC-20261112-postgresql-without-sqlite-fallback](../../../docs/decisions/DEC-20261112-postgresql-without-sqlite-fallback.md).
- Зависимости и режимы:
  - `PostgreSQL` — обязателен (без него `crm-service` не стартует / не готов).
  - `accounts-service` — обязателен для создания запроса и старта checkout; при отказе API возвращает `502`/`503`, действующие `active` операции планирования и аналитики продолжают работать.
  - `messaging-service` — опционален для активации связи (деградация: `channel_id = None` до повторной привязки).
  - Платёжный адаптер (Stripe) — обязателен только для старта checkout и приёма webhook; при отсутствии конфигурации checkout возвращает явную ошибку `503`, не затрагивая чтение существующих связей и аналитики.
- `internal_purge.py` обновляется с учётом новой таблицы `coaching_entitlements` (анонимизация `coach_id`/`athlete_id` и перевод активных entitlements в `revoked`).

### 6. Совместимость и порядок выпуска (`COMPAT`)
- **Потребители:** `gateway` (прозрачный прокси `/api/v1/crm/*`, `/api/v1/messaging/*`), `agent-service` (`coach_athlete_analysis`, `coach_portfolio_analysis`), Flutter-клиент, `crm-service` E2E/unit тесты.
- **Миграция существующих данных (Alembic):**
  1. Legacy-строки `coach_athlete_links` со статусом `paused` переводятся в `ended` (`ended_reason = "migrated_from_paused"`).
  2. Если у одного атлета в legacy-данных окажется более одной строки в `pending`/`accepted`/`active`, миграция оставляет самую свежую (с приоритетом `active`), остальные переводит в `ended` (`ended_reason = "migrated_cardinality_dedup"`), затем удаляет `uq_coach_athlete_pair` и создаёт `uq_one_live_link_per_athlete`.
  3. Активные успешные записи из `coach_athlete_payments` (`valid_until > now`) копируются в `coaching_entitlements` (`provider = 'stripe'`, `status = 'active'`, `currency = UPPER(currency)`).
  4. В `messaging-service` миграция добавляет `direct_pair_key` и заполняет его для уникальных пар existing direct-каналов (если в legacy уже есть дубликаты пары, ключ присваивается самому свежему каналу).
- **Порядок выпуска:**
  1. Применить миграции `messaging-service` и `crm-service`.
  2. Выкатить `messaging-service` (обратно совместимо для всех клиентов).
  3. Выкатить `crm-service` вместе с обновлением Flutter-клиента (экран статуса `accepted` и кнопки «Оплатить» до `active`, удаление UI-действий `paused` и «добавить атлета тренером»). Старые клиенты, пытающиеся отправить `status="paused"` или создать связь тренером, получат явные `422`/`403` вместо тихого некорректного состояния.
  4. Откат: миграция слияния `paused → ended` необратима автоматически (восстановление из бэкапа БД до миграции при необходимости).

## Risks / Trade-offs

- **Конфликт со старым Flutter-клиентом** при переходе `pending → accepted → active` и удалении `paused` → смягчается явным планом совместного релиза и читаемыми кодами ошибок (`403`/`409`/`422`).
- **Переход Stripe с `mode="payment"` на `mode="subscription"`:** требует настройки webhook-событий подписки (`invoice.paid`, `invoice.payment_failed`, `customer.subscription.updated`, `customer.subscription.deleted`, `charge.refunded`, `charge.dispute.created`) в окружении Stripe → смягчается чётким контрактом `BillingDomainEvent`, покрытым интеграционными тестами без зависимости от живого Stripe.
- **Ленивое истечение TTL без внешнего планировщика:** если cron/worker временно не запущен, просроченная строка останется в БД с `status='accepted'` до следующего обращения, но `ACCESS` и создание нового запроса всё равно проверят `expires_at <= now` и переведут её в `expired` в транзакции перед проверкой уникального индекса.
- **Тестовая изоляция:** `services/crm-service/tests/test_crm_service.py` сейчас мокирует `AsyncSession`, но импортирует `crm_service.main` (который импортирует `database.py`). После удаления SQLite fallback тестовый набор должен задавать `CRM_DATABASE_URL` до импорта и использовать disposable PostgreSQL (по образцу `scripts/test_plan_contracts.py`), а безопасный набор нужно зарегистрировать в `scripts/check_changed.py`.
