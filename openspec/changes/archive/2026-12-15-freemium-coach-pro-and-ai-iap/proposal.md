# Proposal

## Why

Текущий биллинг коучинга завязан на `Stripe Connect Express` и обязательный предварительный payout-онбординг тренера, что блокирует Украину и Среднюю Азию, отсекает тренеров требованием ФОП/внешнего KYB до первой заявки и создаёт риск реджекта iOS-клиента по Apple Guideline `3.1.1`. Одновременно AI-функции `agent-service` полностью не монетизированы и не защищены пользовательскими квотами.

В соответствии с принятым решением [DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger](../../../docs/decisions/DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger.md) Фаза 1 монетизации строится на глобально доступных нативных IAP-подписках (`Freemium + CoachPro + AISubscribe`, выплаты сторов напрямую на украинский ФОП) с расчётами тренер–атлет вне приложения (`off_platform`) и сохранением чистых архитектурных точек расширения в коде под будущий транзакционный `CoachPayoutLedger` Фазы 2 ([DEC-20261214](../../../docs/decisions/DEC-20261214-global-coaching-payments-architecture.md)).

## What Changes

1. **Платформенные IAP-подписки и квоты аккаунта (`app-subscriptions-iap`):**
   - Ввести сущность `UserAppSubscription` и журнал идемпотентности `app_subscription_events` в `accounts-service` (проксируемые через `gateway` `/api/v1/subscriptions/*` и внутренний защищённый `X-Internal-Secret` маршрут `/internal/subscriptions/{user_id}/entitlements` для `crm-service` и `agent-service`).
   - Ввести провайдеро-агностичный порт `AppSubscriptionProviderAdapter` с первым адаптером под подписанный webhook `RevenueCat` (`POST /api/v1/subscriptions/webhooks/revenuecat` в `_PUBLIC_PATHS` `gateway` с пробросом `Authorization`, поддержка событий `INITIAL_PURCHASE`/`RENEWAL`/`CANCELLATION`/`BILLING_ISSUE`/`EXPIRATION`/`REFUND`/`TRANSFER`/`TEST`) и синхронный `POST /api/v1/subscriptions/sync` (с rate limit) для мгновенного обновления статуса сразу после покупки / `Restore Purchases` без ожидания webhook.
   - Вычислять эффективный snapshot прав пользователя: `Freemium` (`max_active_athletes = 3`, малая месячная демо-квота AI), `AISubscribe` (полный личный AI), `CoachPro` (безлимит активных атлетов + полный личный и тренерский AI).
   - Обеспечить очистку/отзыв локальных подписок при GDPR-удалении пользователя (`POST /internal/users/{user_id}/purge`).

2. **Контроль прав и месячных квот AI (`ai-usage-quotas`):**
   - Ввести таблицу месячных счётчиков `ai_usage_counters` и единую проверку прав в `agent-service` (с локальным кэшем/внутренним чтением snapshot из `accounts-service` fail-closed) на всех LLM/image-поверхностях: `WS /chat/ws`, `WS /chat/simple`, `POST /training-plans/generate-plan*`, LLM-шагах `POST /agent/plan-mass-edit*` (генерация превью/диффа), `POST /avatars/generate`, а также тренерских AI-тулах (`coach_athletes`, `coach_athlete_plan`). Вести счётчик для всех тарифов с конфигурируемым высоким `PAID_AI_FAIR_USE_*` потолком на платных планах для защиты от злоупотреблений.
   - Оставить бесплатными и незаблокированными без-LLM операции: `POST /avatars/apply`, `GET /avatars/{uid}.png`, просмотр статуса задач и детерминированное применение уже сгенерированного диффа (`WS mass_edit_apply`, `WS schedule_shift_apply`).

3. **Разблокировка витрины Freemium, прямая ссылка тренера и безопасный для App Store жизненный цикл коучинга (`coach-marketplace-discovery`, `coaching-relationships`, `coaching-entitlements`):**
   - **BREAKING** для временного гейтинга `EC-20261214`: снять фильтр `stripe_connect_account_id IS NOT NULL` из каталога `GET /users/coaches/catalog` и `GET /users/all?coach=true` в `accounts-service`, а также убрать отказ `409 Coach payout account is not configured` из `POST /crm/relationships/`.
   - Добавить каноническую прямую ссылку-приглашение на профиль опубликованного тренера (`coaching.share_url` в ответе профиля владельца и публичной карточке при `is_public = true` и `coaching.enabled = true`, собираемую из `PUBLIC_APP_BASE_URL`), позволяющую тренеру приводить своих учеников напрямую на экран отправки стандартного запроса `pending` без обхода правил `1:N` и лимита слотов.
   - Поддержать `settlement_mode = "off_platform"` (`CoachingEntitlement.provider = "off_platform"`) в `crm-service`: тренер активирует заявку атлета (`pending → accepted → active` или `pending → active`) в пределах своей квоты `max_active_athletes` (до `3` бесплатно на `Freemium`, безлимит на `CoachPro`), без платёжных экранов на стороне атлета. При исчерпании бесплатных слотов возвращается `409` (`COACH_ATHLETE_LIMIT_REACHED`).
   - Реализовать мягкую read-only заморозку CRM при истечении `CoachPro` после `grace_period`: существующие связи, данные тренировок атлетов и direct-чаты не удаляются, но для связей сверх бесплатного лимита (`3` самых ранних активных слота) CRM-правки и расширенная/AI-аналитика тренера возвращают `403` (`COACH_PRO_REQUIRED`) до продления `CoachPro` или завершения лишних связей.
   - **Сохранить задел под будущий Леджер (Фаза 2):** сохранить таблицу `coaching_entitlements`, статус `accepted`, порт `BillingProviderAdapter` (`StripeBillingAdapter`) и добавить протокол `SettlementLedgerHook` (`NoOpLedgerHook` для `off_platform`, готовая точка подключения `CoachPayoutLedger` для будущего `platform_managed`-режима), плюс добавить отмену активных серверных подписок `BillingProviderAdapter` в `POST /internal/users/{user_id}/purge`.

4. **Антифрод отзывов без платёжного барьера (`coach-reputation-and-reviews`):**
   - Для `off_platform`-связей открывать право на создание/редактирование отзыва только после накопления конфигурируемого минимального стажа активного ведения (`MIN_OFF_PLATFORM_REVIEW_DAYS = 14` дней), сохранив немедленное право на отзыв после 1 оплаченного периода для будущих транзакционных провайдеров.

### Non-Goals (явно вне границ этого change)

- Внедрение таблиц `coach_payout_ledger` / `coach_payout_accounts` / `coach_payouts` и интеграции `Trolley API` (отложено в Фазу 2 по [DEC-20261214](../../../docs/decisions/DEC-20261214-global-coaching-payments-architecture.md); в данном change закладываются только интерфейсные швы и совместимость данных).
- Изменения Flutter-клиента (`purchases_flutter`, экран пейволла `CoachPro` / `AISubscribe`, кнопка активации слота тренером) во внешнем репозитории `workoutapp_clients` — выполняются отдельным синхронизированным клиентским PR после стабилизации серверных контрактов.
- Web-эквайринг подписок (`RevenueCat Web Billing` на базе Stripe, требующий зарубежное юрлицо, либо `Paddle` MoR) и оплата через `Telegram Stars (XTR)` в `tg_bot` (вывод через Fragment/TON вне счёта украинского ФОП) — не входят в Фазу 1, но архитектурно поддерживаются как будущие адаптеры `AppSubscriptionProviderAdapter`.

### Согласованный объём vs конфигурируемые параметры

- **Согласовано владельцем ([DEC-20261215](../../../docs/decisions/DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger.md)):**
  - `Freemium` тренера: публикация на витрине без payout-аккаунта + до `3` активных атлетов бесплатно (`FREE_MAX_ACTIVE_ATHLETES = 3`).
  - `Freemium` обычного пользователя: малая месячная демо-квота AI.
  - `CoachPro`: безлимит активных атлетов + полный AI (личный и тренерский); при истечении после `grace_period` — мягкая read-only заморозка CRM сверх бесплатного лимита без удаления данных и чатов.
  - `AISubscribe`: полный личный AI для обычных пользователей.
  - Активация `off_platform` связи тренером (`pending → accepted → active` или `pending → active`) без платёжных экранов у атлета; порог отзывов для `off_platform` — `>= 14` дней (`MIN_OFF_PLATFORM_REVIEW_DAYS = 14`).
  - Валидация IAP через `AppSubscriptionProviderAdapter` с первым адаптером под `RevenueCat` webhook + локальный кэш в БД.
- **Конфигурируемые env-параметры (не зашиваются как жёсткие константы домена):**
  - `FREE_MAX_ACTIVE_ATHLETES` (по умолчанию `3`).
  - `FREE_AI_CHAT_MESSAGES_PER_MONTH` (по умолчанию `10`), `FREE_AI_PLAN_GENERATIONS_PER_MONTH` (по умолчанию `1`), `FREE_AI_MASS_EDITS_PER_MONTH` (по умолчанию `3`), `FREE_AI_AVATARS_PER_MONTH` (по умолчанию `1`).
  - `MIN_OFF_PLATFORM_REVIEW_DAYS` (по умолчанию `14`).
  - `REVENUECAT_WEBHOOK_AUTH_SECRET`, `REVENUECAT_SECRET_API_KEY` (для `POST /api/v1/subscriptions/sync`) и маппинг entitlement/product IDs сторов (`REVENUECAT_COACH_PRO_ENTITLEMENT`, `REVENUECAT_AI_SUBSCRIBE_ENTITLEMENT`).
  - Защитные fair-use потолки для платных планов (`PAID_AI_FAIR_USE_AVATARS_PER_MONTH`, `PAID_AI_FAIR_USE_PLANS_PER_MONTH`, `PAID_AI_FAIR_USE_CHAT_PER_MONTH`, `PAID_AI_FAIR_USE_MASS_EDITS_PER_MONTH`).
  - `PUBLIC_APP_BASE_URL` (базовый URL для формирования `coaching.share_url` опубликованного тренера).

## Capabilities

### New Capabilities
- `app-subscriptions-iap`: модель платформенных подписок (`Freemium`, `CoachPro`, `AISubscribe`), идемпотентный приём событий через `AppSubscriptionProviderAdapter` (первый адаптер — `RevenueCat`), вычисление квот аккаунта, `grace_period`, мягкая деградация и GDPR purge.
- `ai-usage-quotas`: серверный контроль прав `AISubscribe` / `CoachPro` и учёт месячных демо-квот `Freemium` на платных контурах `agent-service` с сохранением бесплатности чтения и применения аватара.

### Modified Capabilities
- `coach-marketplace-discovery`: открытие витрины тренеров на `Freemium` без требования `stripe_connect_account_id` / payout-аккаунта; справочный характер цены тренера без внешнего платёжного steering.
- `coaching-relationships`: активация `off_platform` связи тренером в пределах квоты слотов (`FREE_MAX_ACTIVE_ATHLETES` / `CoachPro`), отказ `COACH_ATHLETE_LIMIT_REACHED`, и мягкая read-only заморозка CRM (`COACH_PRO_REQUIRED`) для слотов сверх бесплатного лимита при истечении `CoachPro`.
- `coaching-entitlements`: поддержка `provider = "off_platform"` (`settlement_mode = "off_platform"`), сохранение `BillingProviderAdapter` и добавление хука `SettlementLedgerHook` под будущий `CoachPayoutLedger`, а также отмена серверных подписок при `internal_purge`.
- `coach-reputation-and-reviews`: антифрод-порог минимальной длительности активного ведения (`>= 14` дней) для права на отзыв по `off_platform`-связям при сохранении немедленного права после оплаченного периода для платёжных провайдеров.

## Impact

### Область влияния по карте возможностей (`docs/architecture/system-map.md`)

| Поле | Значение |
| --- | --- |
| Намерение | Запустить глобальную монетизацию Фазы 1 (`Freemium + CoachPro + AISubscribe` через IAP / RevenueCat с выплатами на украинский ФОП), разблокировать витрину тренеров, защитить AI-расходы квотами и сохранить в коде чистые порты под будущий `CoachPayoutLedger` Фазы 2 |
| Возможности | `IDENTITY` (`accounts-service`), `COACHING` (`crm-service`), `AI_AGENT` (`agent-service`), `RUNTIME` / `CLIENT` (`gateway`, контракт для Flutter) |
| Границы и файлы | `services/accounts-service` (`models.py`, Alembic-миграция `user_app_subscriptions` + `app_subscription_events`, `services/subscription_service.py`, `services/users_service.py`, `routers/subscriptions.py`, `routers/internal_purge.py`, `config.py`), `services/crm-service` (`models/entitlements.py`, Alembic-миграция, `services/{relationships_service,entitlement_service,coach_planning_service,reviews_service,subscription_client}.py`, `routers/{relationships,billing,internal_purge}.py`, `config.py`), `services/agent-service` (`models.py`, Alembic-миграция `ai_usage_counters`, `services/{quota_service,subscription_client,event_dispatcher,plan_analysis}.py`, `routers/{training_plans,plan_mass_edit,avatars}.py`, `main.py`, `config.py`), `gateway` (`main.py` `_PUBLIC_PATHS` + проксирование `/api/v1/subscriptions/*` и `/api/v1/subscriptions/webhooks/revenuecat` с сохранением заголовка `Authorization`) |
| Прямые потребители | Flutter-клиент (`purchases_flutter` + `Purchases.logIn(firebaseUid)`, кнопка `Restore Purchases`, кнопка активации слота у тренера, скрытие кнопок Stripe Checkout / Stripe Connect для `off_platform` до сабмита в App Store), `gateway`, внутренние клиенты `crm-service → accounts-service` и `agent-service → accounts-service`, webhook-поток `RevenueCat` |
| Семейства контрактов | **ACCESS** — применимо ([DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md): изоляция подписок и AI-квот строго по `X-User-Id`, защита `/internal/subscriptions/*` через `X-Internal-Secret`, запрет самоактивации связи атлетом, fail-closed проверка прав в `agent-service` и `crm-service`); **EXEC** — применимо ([DEC-20261112-operation-execution-contract.md](../../../docs/decisions/DEC-20261112-operation-execution-contract.md): атомарная активация `CoachAthleteLink + CoachingEntitlement` под `pg_advisory_xact_lock(74101, hashtext(coach_id))` против гонки слотов даже при `0` активных атлетов, атомарное списание AI-квоты, отмена серверных подписок и очистка локальных подписок при `purge`); **DATA** — применимо ([DEC-20261112-data-semantics-contract.md](../../../docs/decisions/DEC-20261112-data-semantics-contract.md): UTC-границы периодов, `current_period_end IS NULL` валидно для бессрочного `off_platform`-entitlement, целочисленные счётчики квот по `YYYY-MM`, неизменяемость `activated_at` для расчёта стажа отзывов и выбора слотов при мягкой заморозке); **EVENT** — применимо ([DEC-20261112-event-delivery-contract.md](../../../docs/decisions/DEC-20261112-event-delivery-contract.md): проверка авторизации webhook `RevenueCat`, идемпотентность по `provider_event_id`, обработка `TRANSFER`/`TEST`, защита от отката состояния устаревшим событием по `event_timestamp` и синхронный `POST /api/v1/subscriptions/sync`); **READY** — применимо ([DEC-20261112-capability-readiness-contract.md](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md): при недоступности `accounts-service` проверка платных квот и активации сверх лимита работает fail-closed с `503`, не ломая бесплатные операции чтения, `mass_edit_apply` и direct-чаты; отсутствие секрета `RevenueCat` отклоняет webhook/sync с `503`); **COMPAT** — применимо ([DEC-20261112-contract-compatibility.md](../../../docs/decisions/DEC-20261112-contract-compatibility.md): существующие `active`-связи и маршруты профиля сохраняют совместимость, но для полноценной работы `off_platform`-активации и прохождения App Store Review `3.1.1` требуется синхронный релиз Flutter-клиента — в старом клиенте у тренера нет кнопки активации в `active`, а у атлета показана кнопка Stripe `Subscribe`) |
| Связанные решения и edge cases | Решения: [DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger.md](../../../docs/decisions/DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger.md) (основное), [DEC-20261214-global-coaching-payments-architecture.md](../../../docs/decisions/DEC-20261214-global-coaching-payments-architecture.md) (Фаза 2), [DEC-20261212-coach-marketplace-model.md](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), 6 контрактов `DEC-20261112-*`. Edge cases: [EC-20261214-coaching-billing-lifecycle-gaps.md](../../../docs/edge-cases/EC-20261214-coaching-billing-lifecycle-gaps.md) (отмена провайдерской подписки сохраняется и расширяется на `purge`; временная блокировка витрины по `stripe_connect_account_id` снимается) |
| Выпуск и миграции | Три независимые Alembic-миграции (`accounts-service`, `crm-service`, `agent-service`) + обновление `_PUBLIC_PATHS` в `gateway`. Переключение новых связей на `off_platform` в production и сабмит IAP в App Store выполняются синхронно с клиентским обновлением `workoutapp_clients` (скрытие Stripe UI + кнопка активации у тренера + `purchases_flutter`) |
