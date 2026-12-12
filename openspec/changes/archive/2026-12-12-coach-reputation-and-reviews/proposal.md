# Proposal

## Why

Текущий механизм отзывов в `crm-service` и синхронизации рейтинга с `accounts-service` имеет три критических разрыва: отзыв разрешён только пока связь `active` или `paused` (заблокирован после `ended`), не проверяется факт реальной оплаты (отзыв можно оставить по неоплаченной связи), уникальность `(link_id, reviewer_id)` позволяет накручивать несколько отзывов при повторных подписках, а обновление агрегатов `PATCH /profile/{user_id}/coaching` в `accounts-service` не защищено секретом и выполняется best-effort без восстановления после сбоя.

## What Changes

- Право оставить или обновить отзыв предоставляется атлету только при наличии хотя бы одного подтверждённого оплаченного периода (`CoachingEntitlement` с фактом оплаты, исключая неоплаченные и отозванные-до-старта записи) и сохраняется как при `active`, так и после завершения связи (`ended`).
- **BREAKING** Ограничение уникальности отзывов переводится с `(link_id, reviewer_id)` на `(coach_id, reviewer_id)` (`uq_coach_reviewer`): у одного атлета не более одного отзыва на одного тренера с возможностью редактирования (`PUT`/`PATCH` либо повторный `POST` обновляет существующий отзыв).
- В `accounts-service` внутренний эндпоинт обновления агрегатов рейтинга `PATCH /profile/{user_id}/coaching` закрывается обязательной проверкой `X-Internal-Secret` (`403` без валидного секрета).
- В `crm-service` вводится устойчивая таблица состояния синхронизации `coach_rating_sync_state` (записывается атомарно в одной транзакции с отзывом) и функция доотправки/сверки `sync_pending_coach_ratings`, гарантирующая согласованность `average_rating`/`review_count` между `crm-service` и `accounts-service` после временных сбоев.

### Границы и non-goals

- Вне scope: ответы тренера на отзывы, ручная модерация/жалобы, удаление отзывов, витринное ранжирование (`coach-marketplace-discovery` уже в main specs).

## Capabilities

### New Capabilities

- `coach-reputation-and-reviews`: правила верифицированных отзывов по факту оплаченного периода (включая после `ended`), редактируемый единственный отзыв на пару и защищённая надёжная синхронизация агрегатов рейтинга между `crm-service` и `accounts-service`.

### Modified Capabilities

Нет.

## Impact

- **Область карты возможностей ([system-map.md](../../../docs/architecture/system-map.md)):** `COACHING / CRM`, `IDENTITY / аккаунты и доступ`.
- **Затронутые сервисы и границы:**
  - `crm-service`: `models/reviews.py`, новая Alembic-миграция (`20261212_rel_entitlements → ...`), `schemas/reviews.py`, `services/reviews_service.py`, `routers/reviews.py`, `routers/internal_purge.py`.
  - `accounts-service`: `routers/profile.py` (`PATCH /profile/{user_id}/coaching` с `X-Internal-Secret`), тесты `accounts-service`.
- **Связанные решения:** [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), [ACCESS](../../../docs/decisions/DEC-20261112-access-contract.md), [EXEC](../../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DATA](../../../docs/decisions/DEC-20261112-data-semantics-contract.md), [EVENT](../../../docs/decisions/DEC-20261112-event-delivery-contract.md), [READY](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [COMPAT](../../../docs/decisions/DEC-20261112-contract-compatibility.md).
- **Применимость шести семейств контрактов:**
  - `ACCESS`: применимо — проверка факта оплаченного периода и роли атлета; защита `PATCH /profile/{user_id}/coaching` секретом `X-Internal-Secret`.
  - `DATA`: применимо — один отзыв на пару `(coach_id, reviewer_id)`, диапазон `1..5`, точный пересчёт `average_rating` и `review_count` из `coach_reviews`.
  - `EXEC`: применимо — отзыв и запись `pending_sync` сохраняются атомарно; сбой HTTP-доставки в `accounts-service` не откатывает отзыв, но фиксирует незавершённую синхронизацию.
  - `EVENT`: применимо — идемпотентная доставка последних агрегатов (`average_rating`, `review_count`) с восстановлением через `sync_pending_coach_ratings` после сбоя/перезапуска.
  - `READY`: применимо — при недоступности `accounts-service` создание/редактирование отзыва остаётся доступным, а отставание проекции явно отслеживается в `coach_rating_sync_state`.
  - `COMPAT`: применимо — миграция дедуплицирует возможные legacy-дубли отзывов одной пары `(coach_id, reviewer_id)` перед созданием `uq_coach_reviewer`; существующий `POST /crm/reviews/links/{link_id}/reviews` сохраняется и поддерживает обновление.
