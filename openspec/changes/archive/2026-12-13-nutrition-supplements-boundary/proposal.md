# Proposal: Nutrition & Supplements Boundary, PostgreSQL-Only Storage & Routing

## Why

Модуль питания и добавок (`services/workouts-service/workouts_service/supplements/` и `gateway/gateway_app/routes/workouts.py`) в текущем коде нарушает сразу несколько принятых контрактов и не работает сквозным образом:
1. **Расхождение маршрутов (`OBS-12`, `COMPAT`):** `gateway/gateway_app/routes/workouts.py` проксирует запросы на `{WORKOUTS_SERVICE_URL}/supplements/...`, тогда как `workouts_service/main.py` подключает `supplements_router` с префиксом `/workouts` (`/workouts/supplements/...`), из-за чего все клиентские вызовы через gateway получают 404.
2. **Неявный in-memory SQLite fallback (`OBS-01`, `READY`):** `supplements/models.py` при отсутствии `SUPPLEMENTS_DATABASE_URL` или ошибке подключения к БД молча создаёт `sqlite:///:memory:`, что прямо противоречит принятому решению `docs/decisions/DEC-20261112-postgresql-without-sqlite-fallback.md` и ведёт к потере данных и ложным подтверждениям записи.
3. **Отсутствие персональной изоляции и несовместимый тип `user_id` (`OBS-02`, `ACCESS`, `DATA`):** `SessionDataModel.user_id` имеет тип `Integer`, маршруты `supplements/routers.py` не используют доверенный principal (`get_current_user_id`), принимают `user_id` из payload/URL, а `GET /supplements/session` возвращает записи всех пользователей. Это нарушает принятое решение `docs/decisions/DEC-20261112-shared-foods-personal-diets.md` («продукты общие, рационы персональные») и `DEC-20261112-access-contract.md`.

## What Changes

- **Исправление маршрутизации (`gateway/gateway_app/routes/workouts.py`):**
  - Обновить все upstream-пути supplements-хендлеров с `{WORKOUTS_SERVICE_URL}/supplements/...` на `{WORKOUTS_SERVICE_URL}/workouts/supplements/...`.
  - Изменить тип path-параметра в `GET /supplements/session/user/{user_id}` с `int` на `str` (Firebase UID).
- **Отказ от SQLite fallback (`services/workouts-service/workouts_service/supplements/models.py` и `routers.py`):**
  - Удалить `sqlite:///:memory:` fallback при отсутствии URL или ошибке подключения.
  - Разрешать только PostgreSQL URL (`SUPPLEMENTS_DATABASE_URL`, с fallback на `WORKOUTS_DATABASE_URL` в синхронном драйвере `postgresql://...`, если отдельный URL не задан, и без подмены на SQLite).
  - При неконфигурированной или недоступной PostgreSQL БД не падать на импорте всего `workouts-service` (`READY`: сбой ограничен зависимой возможностью), а возвращать явный HTTP `503 Service Unavailable` в зависимости `get_db()` на маршрутах supplements без подтверждения несохранённой записи.
- **Персональная граница сессий и общие справочники (`supplements/models.py`, `schemas.py`, `services.py`, `routers.py`):**
  - Изменить `SessionDataModel.user_id` с `Integer` на `String(128)` (`nullable=False`, `index=True`), и обновить `SessionData` / `SessionDataResponse` (`user_id: str | None = None` на входе для совместимости с клиентами, при этом владелец всегда задаётся из доверенного `get_current_user_id`).
  - Добавить зависимость `get_current_user_id` во все session-обработчики:
    - `POST /session` сохраняет сессию с `user_id = current_user_id` (игнорируя чужой `user_id` из тела запроса);
    - `GET /session` возвращает только сессии `current_user_id`;
    - `GET /session/user/{user_id}` возвращает `403 Forbidden`, если `user_id != current_user_id`;
    - `GET/PUT/DELETE /session/{session_id}`, `GET /session/workout/{workout_id}`, `GET /session/applied-plan-workout/{applied_plan_workout_id}` ограничены владельцем `current_user_id` (чужие записи недоступны — `404`/`403`).
  - Справочники `food` / `supplement` / `medication` остаются общими (чтение и добавление доступны аутентифицированным пользователям), а записи внутри `session_data.entries` хранят независимый снимок дозировок рациона пользователя, поэтому правка/удаление записи в рационе A не затрагивает рацион B и описание общего продукта.
- **Автотесты (`services/workouts-service/tests/test_supplements_boundary.py`):**
  - Проверка отсутствия SQLite fallback (пустой URL / невалидный или недоступный PostgreSQL → `503`, engine не `sqlite`).
  - Проверка соответствия маршрутов `gateway/routes/workouts.py` и `workouts_service/main.py` (`/workouts/supplements/...`).
  - Проверка `ACCESS` (Actor A не может читать/изменять/удалять сессии Actor B, `POST /session` игнорирует подменённый `user_id` в payload).
  - Проверка `DEC-20261112-shared-foods-personal-diets`: общий продукт в сессиях A и B — изменение/удаление в сессии A оставляет сессию B и карточку продукта неизменными.

## Capabilities

### New Capabilities
- `nutrition-supplements-boundary`: маршрутизация gateway ↔ workouts, запрет SQLite fallback с явным `503`, и персональная изоляция `session_data` по доверенному principal при общих продуктах.

## Impact

- **Карта возможностей (`docs/architecture/system-map.md`):** закрывает `OBS-01`, `OBS-02`, `OBS-12` в контуре `NUTRITION`.
- **Применимые принятые решения и контракты:**
  - `DEC-20261112-shared-foods-personal-diets.md` (`accepted`)
  - `DEC-20261112-postgresql-without-sqlite-fallback.md` (`accepted`)
  - `DEC-20261112-access-contract.md` (`ACCESS`), `DEC-20261112-capability-readiness-contract.md` (`READY`), `DEC-20261112-data-semantics-contract.md` (`DATA`), `DEC-20261112-contract-compatibility.md` (`COMPAT`).
- **Открытые вопросы / Non-goals:**
  - Роли редактирования/модерации общего каталога продуктов и доступ тренера к рациону атлета этим change не вводятся (остаются отдельным продуктовым решением).
  - Связь `calendar_plans.nutrition_plan` JSON с таблицами `supplements` остаётся вне рамок данного change.
