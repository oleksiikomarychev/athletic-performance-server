# app-subscriptions-iap Specification

## Purpose

Определяет платформенную модель подписок пользователя (`Freemium`, `CoachPro`, `AISubscribe`), провайдеро-агностичный приём событий IAP (`AppSubscriptionProviderAdapter`, первый адаптер — `RevenueCat`), вычисление эффективных квот аккаунта, обработку `grace_period` и очистку при GDPR purge.

## ADDED Requirements

### Requirement: Каталог платформенных подписок и вычисление квот аккаунта
Система SHALL отдавать единый срез прав (`EntitlementSnapshot`) на основе активных подписок `coach_pro` и `ai_subscribe`. На `Freemium` доступны до `FREE_MAX_ACTIVE_ATHLETES` (по умолчанию `3`) активных атлетов и конфигурируемая месячная демо-квота AI. `AISubscribe` SHALL открывать полный личный AI, а `CoachPro` SHALL снимать лимит активных атлетов и включать полный личный и тренерский AI.

#### Scenario: Срез прав для пользователя на Freemium без активных IAP-подписок
- **WHEN** аутентифицированный пользователь без активных записей `UserAppSubscription` запрашивает `GET /api/v1/subscriptions/me` либо внутренний сервис запрашивает `/internal/subscriptions/{user_id}/entitlements` с валидным `X-Internal-Secret`
- **THEN** возвращаются `coach_plan = "free"`, `max_active_athletes = 3` (из конфига), `ai_plan = "free"` и актуальные лимиты бесплатной месячной AI-квоты

#### Scenario: Активная подписка CoachPro включает безлимит атлетов и полный AI
- **WHEN** у пользователя имеется запись `UserAppSubscription` с `product_tier = "coach_pro"` в статусе `active`, `grace_period` или `canceled_at_period_end` до `current_period_end`
- **THEN** срез прав возвращает `coach_plan = "coach_pro"`, `max_active_athletes = null` (безлимит) и `ai_plan = "coach_pro"` с полным доступом к личному и тренерскому AI

#### Scenario: Защита внутреннего маршрута прав подписки секретом
- **WHEN** `/internal/subscriptions/{user_id}/entitlements` вызывается без `X-Internal-Secret` или с неверным секретом
- **THEN** запрос отклоняется с `403` и состояние подписок пользователя не раскрывается

### Requirement: Идемпотентная обработка событий IAP через AppSubscriptionProviderAdapter
Система SHALL принимать входящие события подписок по маршруту `POST /api/v1/subscriptions/webhooks/revenuecat` через `AppSubscriptionProviderAdapter` с проверкой заголовка `Authorization`, идемпотентностью по `(provider, provider_event_id)`, обработкой `TRANSFER`/`TEST` и защитой от stale-событий. Для снятия задержки webhook после покупки система SHALL предоставлять `POST /api/v1/subscriptions/sync` с серверным запросом к `RevenueCat` и rate limit.

#### Scenario: Первичная покупка и продление через RevenueCat webhook обновляют локальный кэш
- **WHEN** поступает валидно авторизованный webhook `POST /api/v1/subscriptions/webhooks/revenuecat` с событием `INITIAL_PURCHASE` или `RENEWAL` для `coach_pro` либо `ai_subscribe`
- **THEN** событие атомарно фиксируется в `app_subscription_events`, а в `user_app_subscriptions` сохраняется статус `active` с актуальным `current_period_end` в UTC

#### Scenario: Синхронизация сразу после покупки и перенос подписки TRANSFER или TEST
- **WHEN** клиент вызывает `POST /api/v1/subscriptions/sync` после успешной покупки/восстановления либо поступает событие `TRANSFER` (`transferred_from` / `transferred_to`) или `TEST`
- **THEN** `sync` запрашивает актуальное состояние у `RevenueCat` серверным ключом и обновляет локальный кэш сразу, `TRANSFER` отзывает права у `transferred_from` и актуализирует `transferred_to`, а `TEST` возвращает `200` без изменения подписок

#### Scenario: Повторная доставка или устаревшее событие webhook не искажают состояние
- **WHEN** `RevenueCat` повторно доставляет уже обработанный `provider_event_id` либо доставляет более старое событие (`event_timestamp` меньше последнего применённого) после `EXPIRATION` или `REVOKED`
- **THEN** обработчик возвращает `200`, не создаёт дубликат и не откатывает статус подписки назад в `active`

#### Scenario: Отклонение неавторизованного webhook или ненастроенного секрета
- **WHEN** webhook `RevenueCat` приходит с неверным заголовком `Authorization` либо при незаданном `REVENUECAT_WEBHOOK_AUTH_SECRET`
- **THEN** при неверной авторизации возвращается `401`/`403`, при незаданном секрете — `503`, и данные подписок не изменяются

### Requirement: Сохранение доступа в grace_period и мягкая деградация при истечении
Система SHALL сохранять полный объём прав подписки на время платёжного `grace_period` стора и переводить подписку в `expired` при подтверждённом истечении периода без удаления пользовательских данных, тренировок или связей коучинга.

#### Scenario: Сбой продления переводит подписку в grace_period без потери доступа
- **WHEN** поступает событие `BILLING_ISSUE` с активным окном `grace_period_expires_at` в будущем
- **THEN** `UserAppSubscription` переходит в `grace_period`, а срез прав продолжает возвращать активный тариф (`coach_pro` или `ai_subscribe`) до окончания окна

#### Scenario: Окончательное истечение подписки возвращает аккаунт к квотам Freemium
- **WHEN** поступает событие `EXPIRATION` либо наступает `current_period_end` у подписки в статусе `canceled_at_period_end`/`grace_period`
- **THEN** статус подписки становится `expired`, срез прав возвращается к `Freemium` (`max_active_athletes = 3`, базовая AI-квота), а данные пользователя сохраняются

### Requirement: Очистка локальных подписок при GDPR purge
Система SHALL при выполнении `POST /internal/users/{user_id}/purge` отзывать и анонимизировать локальные записи `UserAppSubscription` пользователя, не требуя серверной отмены подписки на стороне Apple/Google.

#### Scenario: Удаление аккаунта очищает локальное состояние IAP-подписок
- **WHEN** вызывается `POST /internal/users/{user_id}/purge` с валидным `X-Internal-Secret` для пользователя с локальными записями `UserAppSubscription`
- **THEN** локальные записи подписок переводятся в `revoked` / очищаются от персональных идентификаторов провайдера в рамках транзакции purge
