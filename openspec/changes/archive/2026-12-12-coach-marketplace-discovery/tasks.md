# Tasks

## 1. Допуск тренера и публичные планы автора в plans-service (DATA, READY)

- [x] 1.1 Вынести `COACHING_ELIGIBILITY_THRESHOLD` в конфигурацию `plans-service` (дефолт `0`), исправить `get_my_coaching_eligibility` в `services/plans-service/plans_service/routers/coach_eligibility.py` (`eligible = (0 >= threshold)` при отсутствии планов/adopters).
- [x] 1.2 Добавить эндпоинт `GET /plans/adoption/authors/{author_user_id}/public-plans` в `services/plans-service/plans_service/routers/coach_eligibility.py` с подсчётом `unique_adopters` по публичным root-планам автора.

## 2. Публичная проекция профиля, внутренний биллинг и условия публикации в accounts-service (ACCESS, DATA, EXEC)

- [x] 2.1 Разделить `PublicProfileResponse` и `ProfileResponse` в `services/accounts-service/accounts_service/schemas.py` и `profile_service.py`: убрать `stripe_connect_account_id` из публичного ответа (заменив на `billing_ready`), добавить `average_rating`, `review_count`, `rate_currency="USD"`, и убрать автосоздание записи в `GET /profile/{user_id}` (`404`/`410`).
- [x] 2.2 Добавить защищённый `X-Internal-Secret` маршрут `GET /internal/profile/{user_id}/billing` в `accounts-service` и переключить `services/crm-service/crm_service/services/billing_service.py` на него.
- [x] 2.3 Обновить `PATCH /profile/me/coaching` в `accounts-service`: нормализация `specializations`/`languages` (lowercase, дедупликация), проверка условий публикации при `enabled=true` (`is_public`, `tagline`, непустые `specializations`/`languages`, `rate_amount_minor > 0`, eligibility в `plans-service`).

## 3. Витринный каталог тренеров и gateway (DATA, ACCESS, COMPAT)

- [x] 3.1 Реализовать `search_coaches_catalog` в `services/accounts-service/accounts_service/services/users_service.py` и маршрут `GET /users/coaches/catalog` (поиск `q`, фасеты `specializations`/`languages`, фильтр цены `USD`, `total`, сглаженный Bayesian-рейтинг и сортировки `recommended`/`rating`/`price_asc`/`price_desc`/`last_active`), а также добавить обязательный фильтр `is_public = true` и поле `tagline` в `GET /users/all`.
- [x] 3.2 Обновить `gateway/gateway_app/routes/analytics.py`: добавить `GET /api/v1/coaches/catalog` и перевести `GET/PATCH /api/v1/profile/me` на HTTP-прокси `accounts-service/profile/me` с инвалидацией `_PROFILE_CACHE` при `PATCH`.

## 4. Тесты и верификация

- [x] 4.1 Добавить и обновить тесты в `services/accounts-service/tests/test_accounts_service.py`, `services/plans-service/tests/` и `tests/integration/test_public_training_visibility.py` (порог eligibility `0` и `>0`, публичные планы автора, условия публикации, каталог с Bayesian-ранжированием/поиском/фасетами, `GET /profile/{id}` без утечек и автосоздания, `403`/`200` для `/internal/profile/{id}/billing`, `GET /api/v1/profile/me` на gateway).
- [x] 4.2 Подключить проверку затронутых путей в `scripts/check_changed.py`, прогнать проверки, заполнить таблицу Verification и обновить `docs/architecture/system-map.md`.

## Verification

Ссылки на основания: [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), [ACCESS](../../../docs/decisions/DEC-20261112-access-contract.md), [EXEC](../../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DATA](../../../docs/decisions/DEC-20261112-data-semantics-contract.md), [READY](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [COMPAT](../../../docs/decisions/DEC-20261112-contract-compatibility.md).

Прогон 2026-12-12:
- `uv run --no-sync pytest services/accounts-service/tests services/plans-service/tests/test_coach_eligibility.py tests/integration/test_public_training_visibility.py -q --tb=short` — **33 passed**.
- `python3 scripts/test_coaching_contracts.py` (disposable Docker PostgreSQL 16, регрессия `crm-service` + `messaging-service`) — **21 passed**.
- `openspec validate --all --strict --no-interactive` — **14 passed, 0 failed**.
- Ограничения: unit-тесты `accounts-service`, `coach_eligibility` и `gateway` используют моки `AsyncSession`/HTTP-транспорта; живой Flutter-клиент и production БД в этот прогон не входили.

| Требование | Сценарий | Проверка | Результат | Ограничения |
| --- | --- | --- | --- | --- |
| `coach-marketplace-discovery` / Единый источник истины допуска через PlanAdopter и условия публикации | Порог допуска 0 и ненулевой порог при отсутствии планов | `test_coach_eligibility.py::test_coaching_eligibility_threshold_zero_and_nonzero` | passed (2026-12-12) | Mock `AsyncSession` |
| `coach-marketplace-discovery` / Единый источник истины допуска через PlanAdopter и условия публикации | Отказ публикации при незаполненной карточке, отсутствии цены или сбое plans-service | `test_accounts_service.py::test_update_coaching_profile_validation_and_normalization` | passed (2026-12-12) | `422` при пустых полях, `409` при `is_public=False` |
| `coach-marketplace-discovery` / Единый источник истины допуска через PlanAdopter и условия публикации | Выключение публикации не ломает карточку и текущие связи | `test_accounts_service.py::test_update_coaching_profile_validation_and_normalization` | passed (2026-12-12) | — |
| `coach-marketplace-discovery` / Каталог тренеров с поиском, фасетами и сглаженным ранжированием | Скрытие приватных, удалённых и неопубликованных тренеров из каталога | `test_accounts_service.py::test_users_endpoints`, `test_coaches_catalog_bayesian_ranking_and_facets` | passed (2026-12-12) | SQL-условия `is_public=True`, `deleted_at IS NULL`, `enabled=True`, `rate_amount_minor > 0` |
| `coach-marketplace-discovery` / Каталог тренеров с поиском, фасетами и сглаженным ранжированием | Сглаженное ранжирование предотвращает перекос по одному отзыву | `test_accounts_service.py::test_coaches_catalog_bayesian_ranking_and_facets` (`20×4.9 > 1×5.0` в `rating` и `recommended`) | passed (2026-12-12) | — |
| `coach-marketplace-discovery` / Каталог тренеров с поиском, фасетами и сглаженным ранжированием | Поиск, фасеты и фильтр цены в USD | `test_accounts_service.py::test_coaches_catalog_bayesian_ranking_and_facets` + `test_public_training_visibility.py::test_gateway_profile_me_http_proxy_and_coaches_catalog` | passed (2026-12-12) | — |
| `coach-marketplace-discovery` / Связь карточки тренера с его публичными планами | Чтение публичных планов автора с количеством adopters | `test_coach_eligibility.py::test_list_author_public_plans` | passed (2026-12-12) | Mock `AsyncSession` |
| `coach-marketplace-discovery` / Разделение публичной и приватной проекции профиля | Чужой профиль не раскрывает приватные поля и не создаёт фейковые записи | `test_accounts_service.py::test_get_profile_by_id` (`PublicProfileResponse`, `404` без `db.add`) | passed (2026-12-12) | — |
| `coach-marketplace-discovery` / Разделение публичной и приватной проекции профиля | Защита внутренних платёжных реквизитов секретом | `test_accounts_service.py::test_internal_profile_billing_secret_guard` (`403`/`200`) | passed (2026-12-12) | — |
| `coach-marketplace-discovery` / Разделение публичной и приватной проекции профиля | Полный профиль владельца через gateway | `test_public_training_visibility.py::test_gateway_profile_me_http_proxy_and_coaches_catalog` | passed (2026-12-12) | — |
