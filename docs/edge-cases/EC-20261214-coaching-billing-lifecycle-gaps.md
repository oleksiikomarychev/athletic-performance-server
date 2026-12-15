# EC-20261214-coaching-billing-lifecycle-gaps: незакрытая подписка при active→ended и запрос тренеру без payout-аккаунта

- Статус: verified
- Область / сервисы: `crm-service`, `accounts-service`
- Класс: stale-state / partial-failure
- Обнаружен: 2026-12-14
- Связи: `coaching-relationships`, `coaching-entitlements`, `coach-marketplace-discovery`

## Условие и влияние

1. При досрочном завершении активного коучинга (`PATCH /crm/relationships/{link_id}/status` с `status = "ended"`) связь переходила в `ended`, но рекуррентная подписка у платёжного провайдера (`Stripe`) не отменялась — атлета продолжали списывать в следующем биллинг-цикле.
2. Тренер мог включить `coaching.enabled = true` (что требуется текущим Flutter UI для показа кнопки подключения Stripe) и попадал на витрину (`GET /users/coaches/catalog`, `GET /users/all?coach=true`) и в доступные для запроса цели (`POST /crm/relationships/`) без настроенного `stripe_connect_account_id`, из-за чего атлет получал `409 Coach payout account is not configured` только на этапе оплаты после подтверждения заявки.

## Ожидаемое и фактическое поведение

Ожидаемое:
1. Переход `active → ended` отменяет активную подписку у провайдера до фиксации `ended`, помечает `CoachingEntitlement` как `expired` (сохраняя `current_period_start` для права на отзыв) и при сбое провайдера падает fail-closed (`502`/`503`) без разрыва согласованности.
2. Витрина тренеров требует непустой `stripe_connect_account_id`, а `POST /crm/relationships/` отклоняет запрос с `409`, если у тренера `billing_ready == false`.

Фактическое до исправления:
1. `update_link_status` менял только `CoachAthleteLink.status = "ended"`, не обращаясь к провайдеру и не обновляя `CoachingEntitlement`.
2. `search_coaches_catalog`, `list_users(..., coach=True)` и `create_link` не проверяли наличие payout-аккаунта.

## Воспроизведение

- Версия / commit: `d613a51e` (`staging`)
- Окружение: локальный Python (`uv`) и disposable Docker PostgreSQL (`postgres:16-alpine`)
- Минимальные синтетические данные: связь `coach-end` ↔ `ath-end` с активным `CoachingEntitlement(provider="stripe", external_subscription_id="sub_cancel_1")`; профиль тренера с `coaching.enabled=True`, `billing_ready=False`.
- Команды:
  - `uv run --no-sync pytest services/accounts-service/tests -q --tb=short`
  - `python3 scripts/test_coaching_contracts.py`

## Причина и исправление

- `services/crm-service/crm_service/services/entitlement_service.py`: добавлен метод `cancel_subscription` в протокол `BillingProviderAdapter`.
- `services/crm-service/crm_service/services/billing_service.py`: реализованы `StripeBillingAdapter.cancel_subscription` (идемпотентный на `resource_missing` / уже отменённой подписке, `503` без ключа, `502` при ошибке API) и `cancel_active_subscriptions_for_link`.
- `services/crm-service/crm_service/services/relationships_service.py`: вызов `cancel_active_subscriptions_for_link` при `active → ended` до `commit`; проверка `billing_ready` (с fallback на `stripe_connect_account_id`) в `create_link`.
- `services/accounts-service/accounts_service/services/users_service.py`: добавлен фильтр `stripe_connect_account_id IS NOT NULL` и `!= ""` в `search_coaches_catalog` и `list_users(..., coach=True)`.

## Регрессионная проверка

- `services/accounts-service/tests/test_accounts_service.py::test_coaches_catalog_and_list_require_payout_account`
- `services/crm-service/tests/test_crm_service.py::test_stripe_adapter_cancel_subscription_modes`
- `tests/integration/test_coaching_contracts.py::test_relationships_state_machine_and_cardinality`
- `tests/integration/test_coaching_contracts.py::test_ending_active_link_cancels_provider_subscription_and_preserves_review_eligibility`
- До исправления (2026-12-14, `d613a51e`): `test_coaches_catalog_and_list_require_payout_account` упал (`1 failed, 26 passed`); `test_coaching_contracts.py` упал на обоих новых сценариях (`2 failed, 21 passed`).
- После исправления (2026-12-14): все проверки прошли полностью (PostgreSQL contract suite + accounts unit/integration suites).

## История повторных проверок

| Дата | Версия | Команда / сценарий | Результат и ограничения |
| --- | --- | --- | --- |
| 2026-12-14 | `d613a51e` (pre-fix) | `uv run --no-sync pytest services/accounts-service/tests -q --tb=short` | 1 failed (`test_coaches_catalog_and_list_require_payout_account`), 26 passed |
| 2026-12-14 | `d613a51e` (pre-fix) | `python3 scripts/test_coaching_contracts.py` | 2 failed (`test_relationships_state_machine_and_cardinality`, `test_ending_active_link_cancels_provider_subscription_and_preserves_review_eligibility`), 21 passed |
| 2026-12-14 | post-fix | `python3 scripts/test_coaching_contracts.py` | 24 passed (disposable PostgreSQL, mock `stripe.Subscription.cancel`) |
| 2026-12-15 | `freemium-coach-pro-and-ai-iap` (`DEC-20261215`) | `pytest` (`accounts-service`: 31 passed, `crm-service`: 2 passed, `gateway`: 33 passed, `agent-service`: 24 passed) | Пункт 1 (отмена провайдерской подписки при `active → ended`) сохранён и расширен на `POST /internal/users/{user_id}/purge`. Пункт 2 (временная блокировка витрины и `create_link` по `stripe_connect_account_id`) снят переходом на `Freemium` + `CoachPro` (см. [DEC-20261215](../decisions/DEC-20261215-freemium-iap-subscriptions-and-deferred-ledger.md)). |
