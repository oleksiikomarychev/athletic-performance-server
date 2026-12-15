# coaching-entitlements Delta Specification

## MODIFIED Requirements

### Requirement: Платёжно-агностичный доменный контракт месячной подписки
Система SHALL представлять право на коучинг универсальной сущностью `CoachingEntitlement` с указанием `provider` (`off_platform` в Фазе 1 или идентификатор платёжного шлюза в Фазе 2), справочной цены в `USD`, границ периода и жизненного цикла (`active`, `grace_period`, `canceled_at_period_end`, `expired`, `revoked`). Для `off_platform`-связей `CoachingEntitlement` SHALL создаваться при активации слота тренером без запуска внешнего чекаута атлета; для `platform_managed`-связей SHALL сохраняться старт через `BillingProviderAdapter`.

#### Scenario: Старт оплаты разрешён только для подтверждённой тренером связи
- **WHEN** для связи в режиме `platform_managed` в статусе `accepted` атлет инициирует оплату при заданной цене тренера > 0 в `USD` и готовом `BillingProviderAdapter`
- **THEN** создаётся платёжная сессия провайдера с привязкой к `link_id`, `coach_id` и `athlete_id`, а сама связь остаётся в `accepted` до подтверждения оплаты

#### Scenario: Создание off_platform entitlement при активации слота тренером
- **WHEN** тренер активирует `off_platform`-связь в рамках доступной квоты слотов (`Freemium` или `CoachPro`)
- **THEN** создаётся активный бессрочный `CoachingEntitlement` с `provider = "off_platform"`, `current_period_start = activated_at`, `current_period_end = null` (который `has_active_entitlement_for_link` и `get_subscription_status_for_link` считают активным до `ended`), без обращения к внешнему платёжному шлюзу

#### Scenario: Запрет оплаты для неподтверждённой, просроченной или чужой связи
- **WHEN** платёжную сессию пытается инициировать посторонний пользователь, тренер либо атлет для `off_platform`-связи или связи в статусе `pending`, `expired`, `declined`, `cancelled`, `ended`
- **THEN** операция отклоняется с ошибкой прав или конфликта состояния и платёжная сессия не создаётся

#### Scenario: Статус подписки отражает доменное состояние без утечки деталей провайдера
- **WHEN** атлет или тренер запрашивает статус подписки по своей связи
- **THEN** возвращаются актуальный доменный статус, `settlement_mode` / `provider`, границы периода, справочная сумма в `USD` и признак автопродления без утечки секретов провайдера

## ADDED Requirements

### Requirement: Точки расширения под будущий транзакционный леджер и полная очистка при purge
Система SHALL сохранять интерфейс `BillingProviderAdapter` и подключать доменный протокол `SettlementLedgerHook` на событиях подтверждения/продления/отзыва оплаты (`NoOpLedgerHook` для `off_platform`, точка расширения для `CoachPayoutLedger` Фазы 2). При GDPR-удалении пользователя (`POST /internal/users/{user_id}/purge`) `crm-service` SHALL завершать активные связи и отменять активные рекуррентные подписки у `BillingProviderAdapter` до фиксации `ended`.

#### Scenario: Вызов SettlementLedgerHook при активации и продлении без блокировки off_platform
- **WHEN** обрабатывается активация `off_platform`-связи либо верифицированное событие оплаты/отзыва через `BillingProviderAdapter`
- **THEN** доменный сервис вызывает зарегистрированный `SettlementLedgerHook` в единой транзакции (в Фазе 1 `NoOpLedgerHook` завершается успешно без внешних зависимостей)

#### Scenario: GDPR purge завершает связи и отменяет активные серверные подписки провайдера
- **WHEN** вызывается `POST /internal/users/{user_id}/purge` для пользователя, имеющего активную связь с рекуррентной подпиской `BillingProviderAdapter` или `off_platform`-связь
- **THEN** для транзакционной подписки вызывается `cancel_subscription` у провайдера до фиксации `ended`, для `off_platform` связь переводится в `ended` без внешнего вызова, а `CoachingEntitlement` помечается истёкшим/отозванным
