# Tasks

## 1. Схема отзывов, состояние синхронизации и миграция в crm-service (DATA, EVENT, COMPAT)

- [x] 1.1 Обновить `services/crm-service/crm_service/models/reviews.py` и `models/__init__.py`: заменить `uq_link_reviewer` на `uq_coach_reviewer (coach_id, reviewer_id)` и добавить модель `CoachRatingSyncState` (`coach_rating_sync_state`).
- [x] 1.2 Создать Alembic-миграцию `crm-service` (от `20261212_rel_entitlements`) с дедупликацией legacy-отзывов по `(coach_id, reviewer_id)`, заменой constraint и созданием `coach_rating_sync_state`; обновить `internal_purge.py`.

## 2. Защита accounts-service и логика отзывов + надёжная синхронизация (ACCESS, EXEC, EVENT)

- [x] 2.1 Закрыть `PATCH /profile/{user_id}/coaching` в `services/accounts-service/accounts_service/routers/profile.py` обязательной проверкой `X-Internal-Secret` (`403` при отсутствии/несовпадении).
- [x] 2.2 Переписать `services/crm-service/crm_service/services/reviews_service.py` и `routers/reviews.py`: проверка факта ≥ 1 оплаченного периода для `active` и `ended` связей, upsert (редактирование) единственного отзыва на пару (`POST` и `PUT`), атомарная запись `coach_rating_sync_state`, доставка с `X-Internal-Secret` и функция восстановления `sync_pending_coach_ratings`.

## 3. Тесты и верификация

- [x] 3.1 Обновить `services/accounts-service/tests/test_accounts_service.py` (проверка `403`/`200` для `PATCH /profile/{id}/coaching`) и добавить в `tests/integration/test_coaching_contracts.py` тесты на disposable PostgreSQL для миграции `uq_coach_reviewer`, права на отзыв (`active`/`ended` с оплатой vs `403` без оплаты/тренер/чужой), редактирования отзыва без дублей и восстановления синхронизации после сбоя `accounts-service`.
- [x] 3.2 Прогнать `python3 scripts/check_changed.py --worktree` (OpenSpec + `coaching-contracts` + `accounts` + `workflow`), заполнить таблицу Verification и обновить `docs/architecture/system-map.md`.

## Verification

Ссылки на основания: [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), [ACCESS](../../../docs/decisions/DEC-20261112-access-contract.md), [EXEC](../../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DATA](../../../docs/decisions/DEC-20261112-data-semantics-contract.md), [EVENT](../../../docs/decisions/DEC-20261112-event-delivery-contract.md), [READY](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [COMPAT](../../../docs/decisions/DEC-20261112-contract-compatibility.md).

Прогон 2026-12-12:
- `openspec validate --all --strict --no-interactive` — **15 passed, 0 failed**.
- `uv run --no-sync pytest services/accounts-service/tests services/plans-service/tests/test_coach_eligibility.py tests/integration/test_public_training_visibility.py -q --tb=short` — **33 passed**.
- `python3 scripts/test_coaching_contracts.py` (disposable Docker `postgres:16-alpine`, включая реальный Alembic `upgrade head` до `20261212_reviews_sync`) — **22 passed**.
- `python3 -m unittest discover -s scripts/tests -v` — **23 passed**.
- Ограничения: HTTP-вызов `crm → accounts` в тесте восстановления синхронизации замокан на границе `_push_rating_to_accounts`; отдельный фоновый cron для `sync_pending_coach_ratings`, production БД и Flutter UI в этот прогон не входили.

| Требование | Сценарий | Проверка | Результат | Ограничения |
| --- | --- | --- | --- | --- |
| `coach-reputation-and-reviews` / Право на отзыв по факту оплаченного периода включая завершённые связи | Атлет с оплаченным периодом оставляет отзыв в active и после ended | `test_coaching_contracts.py::test_reviews_paid_period_editable_and_durable_rating_sync` (`POST` в `active`, `PUT` после `ended`) | passed (2026-12-12) | Реальный PostgreSQL 16 |
| `coach-reputation-and-reviews` / Право на отзыв по факту оплаченного периода включая завершённые связи | Отказ для неоплаченной связи, тренера или постороннего пользователя | `test_coaching_contracts.py::test_reviews_paid_period_editable_and_durable_rating_sync` (`403` для неоплаченной связи, тренера и чужого) | passed (2026-12-12) | — |
| `coach-reputation-and-reviews` / Единственный редактируемый отзыв от атлета на тренера | Редактирование существующего отзыва без дублирования | `test_coaching_contracts.py::test_reviews_paid_period_editable_and_durable_rating_sync` (upsert, `len(all_reviews) == 1`, `avg 4.0 → 5.0`) + Alembic `20261212_reviews_sync` | passed (2026-12-12) | — |
| `coach-reputation-and-reviews` / Защищённая и надёжная синхронизация агрегатов рейтинга | Отклонение неаутентифицированного обновления рейтинга в accounts-service | `test_accounts_service.py::test_update_coaching_rating_crm` (`403` без/с неверным секретом, `200` с `X-Internal-Secret`) | passed (2026-12-12) | — |
| `coach-reputation-and-reviews` / Защищённая и надёжная синхронизация агрегатов рейтинга | Восстановление синхронизации после временного отказа accounts-service | `test_coaching_contracts.py::test_reviews_paid_period_editable_and_durable_rating_sync` (`pending_sync=True`, `attempts=1` → `sync_pending_coach_ratings` → `pending_sync=False`) | passed (2026-12-12) | `_push_rating_to_accounts` замокан |
