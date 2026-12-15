# DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger: монетизация Freemium + CoachPro + AISubscribe через IAP и сохранение задела под будущий CoachPayoutLedger

- Статус: accepted
- Дата: 2026-12-15
- Область / сервисы: платформенные IAP-подписки (`CoachPro`, `AISubscribe`), квоты AI, витрина и жизненный цикл коучинга, антифрод отзывов и архитектурные точки расширения под будущий транзакционный леджер; `accounts-service`, `crm-service`, `agent-service`, `gateway`, Flutter-клиент (`workoutapp_clients`)
- Связи: [DEC-20261212-coach-marketplace-model](DEC-20261212-coach-marketplace-model.md), [DEC-20261214-global-coaching-payments-architecture](DEC-20261214-global-coaching-payments-architecture.md) (Фаза 2), [ACCESS](DEC-20261112-access-contract.md), [EXEC](DEC-20261112-operation-execution-contract.md), [DATA](DEC-20261112-data-semantics-contract.md), [EVENT](DEC-20261112-event-delivery-contract.md), [READY](DEC-20261112-capability-readiness-contract.md), [COMPAT](DEC-20261112-contract-compatibility.md), [EC-20261214-coaching-billing-lifecycle-gaps](../edge-cases/EC-20261214-coaching-billing-lifecycle-gaps.md), specs `app-subscriptions-iap`, `ai-usage-quotas`, `coach-marketplace-discovery`, `coaching-relationships`, `coaching-entitlements`, `coach-reputation-and-reviews`, change `freemium-coach-pro-and-ai-iap`
- Кем и когда согласовано: владелец проекта в чате 2026-12-15
- Основание: владелец выбрал модель Фазы 1 `Freemium + CoachPro (IAP для тренеров) + AISubscribe (IAP для обычных пользователей)` с сохранением в коде пространства под будущий транзакционный леджер и явно подтвердил продуктовые параметры: (1) Freemium тренера — до `3` активных атлетов бесплатно + витрина, Freemium пользователя — малая месячная демо-квота AI; (2) `CoachPro` включает полный AI (личный + тренерский) и безлимит атлетов, а при истечении `CoachPro` после `grace_period` применяется мягкая read-only заморозка CRM сверх бесплатного слота; (3) активация `off_platform`-связи выполняется тренером (`pending → accepted → active` или `pending → active`) без платёжных экранов у атлета, а право на отзыв по `off_platform`-связи открывается после `>= 14` дней активного ведения; (4) валидация IAP строится через порт `AppSubscriptionProviderAdapter` с первым адаптером под `RevenueCat` webhook (только Apple IAP и Google Play под украинский ФОП, без RevenueCat Web Billing/Stripe) + локальный кэш в БД, при этом `platform-inflow-coach-payout-ledger` выводится из активных changes как целевая Фаза 2; (5) снято ограничение `DEC-20261212` на внешние ссылки-приглашения на профиль тренера для ускорения заполнения бесплатных слотов и конверсии в `CoachPro`.
- Заменяет / заменено: заменяет для Фазы 1 [DEC-20261214-global-coaching-payments-architecture](DEC-20261214-global-coaching-payments-architecture.md) (сохраняя `DEC-20261214` как целевой план Фазы 2 для транзакционного эквайринга и `CoachPayoutLedger`) и уточняет платёжную модель и антифрод отзывов из [DEC-20261212-coach-marketplace-model](DEC-20261212-coach-marketplace-model.md).

## Контекст

Модель Фазы 2 из [DEC-20261214-global-coaching-payments-architecture](DEC-20261214-global-coaching-payments-architecture.md) (`US LLC / UK Ltd` + прямой эквайринг + `CoachPayoutLedger` + `Trolley` для выплат тренерам-физлицам) снимает блокер `Stripe Connect`, но требует открытия и обслуживания зарубежного юрлица, настройки глобального расчёта косвенных налогов, прохождения андеррайтинга массовых выплат и несёт риск оттока пар тренер–атлет со 2-го месяца в сторонние мессенджеры ради экономии процента комиссии.

При этом для запуска монетизации с украинским ФОП на всех целевых рынках (`США, Европа, Украина/СНГ, Средняя Азия`) без требования ФОП от тренеров и без риска реджекта по Apple Guideline `3.1.1` оптимальна SaaS-модель на базе нативных подписок Apple App Store / Google Play Billing:

1. Apple и Google выступают Merchant of Record: принимают карты/Apple Pay/Google Pay глобально, сами рассчитывают и платят VAT/Sales Tax и отправляют чистую ежемесячную выплату SWIFT-переводом напрямую на валютный счёт украинского ФОП.
2. Тренеры и атлеты рассчитываются между собой вне приложения (`off_platform`), поэтому платформа не хранит чужие средства (нет PSD2 / money transmission) и не нуждается в payout-инфраструктуре в Фазе 1.
3. При этом архитектура кода не должна сжигать мосты к будущему транзакционному маркетплейсу и `CoachPayoutLedger` (`DEC-20261214`).

## Решение

### 1. Разделение двух контуров прав (задел под будущий Леджер)
Система строго разделяет две независимые доменные сущности:
- **Контур 1 — Платформенные подписки пользователя (`UserAppSubscription`, `app-subscriptions-iap`):**
  - Управляет IAP-подписками пользователя перед приложением: `coach_pro` и `ai_subscribe`.
  - Входящие события сторов нормализуются через провайдеро-агностичный порт `AppSubscriptionProviderAdapter` (первый адаптер — `RevenueCat` webhook с проверкой подписи/авторизации и идемпотентной дедупликацией; локальный кэш прав хранится в PostgreSQL, чтобы `crm-service` и `agent-service` проверяли квоты без синхронных походов во внешний API).
  - Вычисляет эффективный snapshot прав пользователя (`coach_plan`: `free` | `coach_pro`, `max_active_athletes`, `ai_plan`: `free` | `ai_subscribe` | `coach_pro`).
- **Контур 2 — Право на ведение конкретной пары тренер–атлет (`CoachingEntitlement`, `crm-service`):**
  - Существующая сущность `CoachingEntitlement` и проверки доступа к CRM/тренировкам (`coach_planning_service`, `plan_analysis.verify_coach_athlete_access`) **сохраняются полностью**.
  - В Фазе 1 для расчётов вне приложения используется режим `settlement_mode = "off_platform"` (`CoachingEntitlement.provider = "off_platform"`).
  - В коде `crm-service` **сохраняются** порт `BillingProviderAdapter`, `StripeBillingAdapter` (выключенный/опциональный по конфигурации) и добавляется доменный хук `SettlementLedgerHook` (`NoOpLedgerHook` в Фазе 1; в Фазе 2 — запись начислений/сторно в `CoachPayoutLedger` из [DEC-20261214](DEC-20261214-global-coaching-payments-architecture.md) при `settlement_mode = "platform_managed"`).

### 2. Тарифы, квоты и взаимодействие `Freemium`, `CoachPro` и `AISubscribe`
- **Freemium (бесплатно для всех):**
  - **Тренер:** публикация карточки на витрине (`GET /coaches/catalog`, `GET /users/all?coach=true`) без требования `stripe_connect_account_id` / `billing_ready`, свободный direct-чат и ведение до **`3` активных атлетов** (`FREE_MAX_ACTIVE_ATHLETES = 3`, конфигурируемо).
  - **Обычный пользователь:** малая конфигурируемая месячная демо-квота на AI-функции `agent-service` (`FREE_AI_CHAT_MESSAGES_PER_MONTH`, `FREE_AI_PLAN_GENERATIONS_PER_MONTH`, `FREE_AI_MASS_EDITS_PER_MONTH`, `FREE_AI_AVATARS_PER_MONTH`), при этом `POST /avatars/apply` и `GET /avatars/{uid}.png` всегда бесплатны.
- **`AISubscribe` (IAP для обычных пользователей):**
  - Открывает полный доступ к личным AI-поверхностям `agent-service` (чат `/chat/ws` и `/chat/simple`, генерация планов `/training-plans/*`, AI mass-edit и сдвиг расписания `/agent/plan-mass-edit*`, генерация AI-аватаров `/avatars/generate`) в рамках fair-use защиты.
- **`CoachPro` (IAP для тренеров):**
  - Снимает лимит активных атлетов (`max_active_athletes = unlimited`) **и уже включает полный доступ к AI** (как личные AI-функции, так и тренерские AI-инструменты `coach_athletes` / `coach_athlete_plan`).
- **Истечение `CoachPro` (`grace_period` → `expired`):**
  - В статусе `grace_period` стора доступ сохраняется полностью.
  - После перехода `CoachPro` в `expired` при наличии более `FREE_MAX_ACTIVE_ATHLETES` активных связей **связи не разрываются, данные атлетов и direct-чаты не удаляются**. Включается **мягкая read-only заморозка CRM**: слоты в пределах бесплатного лимита (`3` самых ранних по `activated_at` / `created_at` активных атлета) остаются полностью рабочими, а для связей сверх бесплатного лимита мутации тренировок и расширенная/портфельная CRM-аналитика (включая тренерские AI-тулы по этим атлетам) блокируются с детерминированным кодом `403 COACH_PRO_REQUIRED` до продления `CoachPro` или ручного завершения лишних связей тренером.

### 3. Безопасный для App Store (`3.1.1`) жизненный цикл `off_platform` связи и прямая ссылка тренера
- На витрине ставка тренера (`rate_amount_minor` в `USD`) отображается исключительно как справочный ориентир; в мобильном UI и API Фазы 1 отсутствуют платёжные экраны атлета, поля банковских реквизитов и призывы к внешней оплате.
- **Прямая публичная ссылка на профиль тренера:** снимается ограничение `DEC-20261212` на инвайт-ссылки для внешних клиентов — опубликованный тренер (`is_public = true`, `coaching.enabled = true`) получает каноническую share-ссылку на свой профиль, по которой внешний ученик открывает карточку тренера в приложении/вебе и проходит штатный путь (`direct-чат` / заявка `pending` → активация тренером в рамках квоты слотов).
- Атлет по-прежнему единственный инициатор запроса (`pending`, кардинальность `1:N` — у атлета не более 1 живой связи).
- Для `settlement_mode = "off_platform"` **тренер** может перевести заявку `pending → accepted → active` либо напрямую `pending → active` (активация слота коучинга). Атлет по-прежнему не может самостоятельно переводить связь в `accepted` или `active`.
- Перед активацией `crm-service` проверяет квоту тренера (`active_links_count < max_active_athletes`). При исчерпании бесплатных `3` слотов возвращается детерминированный отказ `409` (`COACH_ATHLETE_LIMIT_REACHED`), по которому клиент показывает нативный IAP-пейволл `CoachPro`.

### 4. Антифрод отзывов (`coach-reputation-and-reviews`)
- Для `CoachingEntitlement` с `provider == "off_platform"` право оставить/обновить отзыв на тренера открывается только при накоплении минимального реального стажа активного ведения — по умолчанию **`>= 14` дней** (`MIN_OFF_PLATFORM_REVIEW_DAYS = 14`, конфигурируемо).
- Для будущих транзакционных провайдеров (`provider != "off_platform"`, Фаза 2 с леджером) сохраняется немедленное право на отзыв по факту подтверждённого оплаченного периода.

### 5. GDPR Purge (`internal_purge`)
- `POST /internal/users/{user_id}/purge` отзывает/анонимизирует локальные записи `UserAppSubscription`, завершает активные связи коучинга и отменяет любые активные серверные подписки `BillingProviderAdapter` (для обратной совместимости со старыми/будущими `platform_managed` связями). Поскольку Apple/Google не позволяют серверу принудительно отменять IAP-подписку в Apple ID / Google Play, клиент показывает пользователю предупреждение об отмене автопродления в настройках стора до удаления аккаунта.

## Альтернативы и причины

- **Немедленный запуск `US LLC + Stripe Principal + CoachPayoutLedger + Trolley` (`DEC-20261214`):** отложен в **Фазу 2** из-за организационных, юридических и налоговых затрат на старте, при сохранении всех точек расширения (`CoachingEntitlement`, `BillingProviderAdapter`, `SettlementLedgerHook`, статус `accepted`) в кодовой базе Фазы 1.
- **Прямая серверная интеграция `App Store Server API v2` + `Google Play RTDN` без `RevenueCat`:** отклонена как первый адаптер из-за удвоенной сложности поддержки двух криптографических протоколов на старте; при этом абстракция `AppSubscriptionProviderAdapter` позволяет добавить прямые адаптеры позже без изменения доменной логики.
- **Автоматическое завершение (`ended`) связей сверх лимита при истечении `CoachPro`:** отклонено ради сохранения UX — мягкая read-only заморозка позволяет тренеру продлить подписку через пару дней без повторного сбора заявок от атлетов.

## Последствия

- Незакоммиченный черновик `openspec/changes/platform-inflow-coach-payout-ledger` удаляется из активных changes (его модель леджера остаётся зафиксированной в [DEC-20261214](DEC-20261214-global-coaching-payments-architecture.md) как целевая Фаза 2).
- Создаётся новый OpenSpec change `freemium-coach-pro-and-ai-iap`, затрагивающий `accounts-service`, `crm-service`, `agent-service`, `gateway` и последующую интеграцию `purchases_flutter` во внешнем Flutter-клиенте.
- Временный гейтинг витрины и `create_link` по `stripe_connect_account_id` из [EC-20261214-coaching-billing-lifecycle-gaps](../edge-cases/EC-20261214-coaching-billing-lifecycle-gaps.md) снимается в пользу `Freemium` + квоты слотов.

## Проверка и пересмотр

- Реализуется и верифицируется через OpenSpec change `freemium-coach-pro-and-ai-iap` с проверкой контрактов `ACCESS`, `EXEC`, `DATA`, `EVENT`, `READY`, `COMPAT`.
- Повод для пересмотра / перехода к Фазе 2: рост базы тренеров с запросом на встроенный эскроу/приём оплат от атлетов внутри приложения и регистрация зарубежного юрлица платформы (возврат к контуру `CoachPayoutLedger` из [DEC-20261214](DEC-20261214-global-coaching-payments-architecture.md)).
