# Design

## Context

Change завершает 4-й контур принятой модели рынка ([DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md)): верифицированные отзывы по факту оплаченного периода (включая `ended`), один редактируемый отзыв на пару `(coach_id, reviewer_id)` и защищённую надёжную синхронизацию агрегатов рейтинга `crm-service → accounts-service`.

## Goals / Non-Goals

**Goals:**
- Заменить проверку статуса `status IN ('active', 'paused')` на проверку реального оплаченного периода (`CoachingEntitlement` с оплаченным периодом или legacy `CoachAthletePayment` со статусом `succeeded`), разрешив отзывы при `active` и `ended`.
- Обеспечить на уровне БД уникальность `(coach_id, reviewer_id)` (`uq_coach_reviewer`) и upsert/редактирование отзыва.
- Защитить `PATCH /profile/{user_id}/coaching` в `accounts-service` секретом `X-Internal-Secret`.
- Ввести в `crm-service` таблицу состояния синхронизации `coach_rating_sync_state` (записывается в одной транзакции с отзывом) и функцию восстановления `sync_pending_coach_ratings`.

**Non-Goals:**
- Ответы тренера на отзывы, модерация/жалобы, удаление отзывов.

## Decisions

### 1. Схема данных и миграция (`DATA`, `COMPAT`)
- В `coach_reviews` (`services/crm-service/crm_service/models/reviews.py`):
  - Убираем `UniqueConstraint("link_id", "reviewer_id", name="uq_link_reviewer")`.
  - Добавляем `UniqueConstraint("coach_id", "reviewer_id", name="uq_coach_reviewer")`.
- Новая таблица `coach_rating_sync_state`:
  - `coach_id` (`String(255)`, PK)
  - `average_rating` (`Float`, nullable)
  - `review_count` (`Integer`, nullable=False, default=0)
  - `pending_sync` (`Boolean`, nullable=False, default=True, index=True)
  - `attempts` (`Integer`, nullable=False, default=0)
  - `last_error` (`Text`, nullable=True)
  - `synced_at` (`DateTime(timezone=True)`, nullable=True)
  - `updated_at` (`DateTime(timezone=True)`, nullable=False)
- Alembic-миграция (`revises: 20261212_rel_entitlements`):
  - Дедуплицирует legacy-дубли `coach_reviews` по `(coach_id, reviewer_id)` (оставляя самую свежую запись по `updated_at DESC, id DESC`), удаляет `uq_link_reviewer`, создаёт `uq_coach_reviewer` и таблицу `coach_rating_sync_state`.
- `internal_purge.py` обновляется: удаляет/очищает строку `coach_rating_sync_state` при purge тренера.

### 2. Проверка права на отзыв и upsert (`ACCESS`, `DATA`)
- Helper `_has_paid_period_for_pair(db, coach_id, athlete_id) -> bool`:
  - Проверяет наличие хотя бы одной записи в `coaching_entitlements`, где `coach_id == coach_id`, `athlete_id == athlete_id`, `status IN ('active', 'canceled_at_period_end', 'grace_period', 'expired')` и `current_period_start IS NOT NULL` — либо legacy `coach_athlete_payments` с `status == 'succeeded'`.
- `upsert_review_for_link(db, link_id, acting_user_id, payload)` (используется в `POST /crm/reviews/links/{link_id}/reviews` и `PUT /crm/reviews/links/{link_id}/reviews`):
  1. Загружает `link` (`404` если нет).
  2. Проверяет `link.athlete_id == acting_user_id` и `link.status in ('active', 'ended')` → иначе `403`.
  3. Проверяет `_has_paid_period_for_pair(db, link.coach_id, acting_user_id)` → иначе `403` ("At least one paid coaching period is required to leave a review").
  4. Ищет существующий `CoachReview` по `(coach_id=link.coach_id, reviewer_id=acting_user_id)`:
     - Если найден — обновляет `rating`, `comment`, `link_id`, `updated_at = now`.
     - Если не найден — создаёт новый `CoachReview`.
  5. В **той же транзакции** пересчитывает `COUNT(id)` и `AVG(rating)` по `coach_reviews` для `coach_id` и делает upsert в `coach_rating_sync_state` (`average_rating`, `review_count`, `pending_sync=True`, `updated_at=now`), затем `await db.commit()`.
  6. После commit вызывает `await sync_coach_rating_to_accounts(db, coach_id)` (передавая `X-Internal-Secret`).

### 3. Защита и надёжная доставка агрегатов (`ACCESS`, `EVENT`, `EXEC`, `READY`)
- В `accounts-service/accounts_service/routers/profile.py`:
  - `PATCH /profile/{user_id}/coaching` проверяет `X-Internal-Secret == settings.INTERNAL_GATEWAY_SECRET` → `403` при отсутствии/несовпадении.
- В `crm-service/crm_service/services/reviews_service.py`:
  - `sync_coach_rating_to_accounts(db, coach_id)` отправляет `PATCH {ACCOUNTS_SERVICE_URL}/profile/{coach_id}/coaching` с `X-Internal-Secret` и `{average_rating, review_count}` (идемпотентное состояние — повторная доставка не искажает агрегаты, `EVENT-1`).
  - При `2xx`: обновляет `coach_rating_sync_state` (`pending_sync=False`, `synced_at=now`, `last_error=None`).
  - При сетевой ошибке / `>=400`: оставляет `pending_sync=True`, инкрементирует `attempts`, записывает `last_error` (`EVENT-2`).
  - `sync_pending_coach_ratings(db, limit=100)` выбирает все строки `coach_rating_sync_state` с `pending_sync=True` и повторяет доставку.

## Risks / Trade-offs

- **Совместимость `test_accounts_service.py`:** тест `test_update_coaching_rating_crm` раньше вызывал `PATCH /profile/{id}/coaching` без секрета — обновляем тест на проверку `403` без секрета и `200` с `X-Internal-Secret`.
- **Отсутствие отдельного фонового воркера в `crm-service`:** `sync_pending_coach_ratings` работает синхронно после commit (happy path мгновенный) и вызывается как reconcile-функция (при повторном вызове/фоновой задаче); при необходимости её можно повесить на периодический cron/worker без изменения схемы.
