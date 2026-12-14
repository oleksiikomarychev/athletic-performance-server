# Tasks

## 1. Gateway: доверенный `X-User-Id`, очистка заголовков, Path Traversal и редиректы

- [x] 1.1 Вынести единую зависимость `get_authenticated_uid(request)` из `request.state.user["uid"]` и удалить локальные `get_current_user_id`, читающие клиентский `X-User-Id`, в `gateway/gateway_app/routes/rpe.py`, `gateway/gateway_app/routes/exercises.py` и `gateway/gateway_app/routes/workouts.py`.
- [x] 1.2 Заменить прямое копирование `request.headers` / `dict(request.headers)` на allowlist-хелпер `_forward_headers(request)` (исключающий клиентские `X-User-Id`, `X-Internal-Secret`, `Authorization`) в `gateway/gateway_app/routes/messaging.py`, `gateway/gateway_app/routes/social.py`, `gateway/gateway_app/routes/workouts.py` (`/supplements/*`) и `gateway/gateway_app/routes/account.py` (`/users`).
- [x] 1.3 Добавить валидатор `validate_proxy_path` (запрет `..`, `%2e`, `\`, `?`, `#`, управляющих символов, выхода за разрешённый префикс и `/internal/`) во все catch-all прокси и динамические path-параметры (`rpe`, `exercises`, `crm`, `plans`, `sessions`, `user_max`, `workouts`, `social`, `messaging`, `analytics`, `main.py`).
- [x] 1.4 Отключить `follow_redirects=False` в `_proxy_request` (`gateway/gateway_app/main.py`) и прокси-вызовах; добавить регрессионные тесты `gateway` на подмену `X-User-Id`, проброс `X-Internal-Secret`, Path Traversal к `/internal/*`, `3xx`-редирект и разрешённый сценарий.

## 2. WebSocket Firebase `audience` (fail-closed)

- [x] 2.1 В `services/agent-service/agent_service/main.py` передавать `audience=firebase_project_id` в `verify_firebase_token(...)`, проверять `aud`/`iss` и отклонять подключение (fail-closed) при незаданном `FIREBASE_PROJECT_ID`.
- [x] 2.2 В `messaging-service/websocket_handler.py` передавать `audience=firebase_project_id` в `verify_firebase_token(...)`, проверять `aud`/`iss` и закрывать соединение с `4401` при незаданном `FIREBASE_PROJECT_ID` (когда `WS_ALLOW_UNVERIFIED_USER_ID=false`).
- [x] 2.3 Проверить наличие `FIREBASE_PROJECT_ID` в `.env.example` / `docker-compose.yml` и добавить unit/integration тесты для обоих сервисов (токен чужого проекта, пустой `FIREBASE_PROJECT_ID`, валидный токен своего проекта).

## 3. AI-агент: контроль доступа в `analyze_plan_progress`

- [x] 3.1 В `services/agent-service/agent_service/services/screen_tools_builder.py` убрать параметр `athlete_id` из схемы инструмента `analyze_plan_progress` на не-тренерских экранах (`active_plan`, `plan_details`).
- [x] 3.2 В `services/agent-service/agent_service/services/plan_analysis.py` запретить подстановку произвольного `athlete_id` в `X-User-Id`; для `coach_athlete_plan` при `athlete_id != user_id` выполнять серверную проверку активной оплаченной связи через `crm-service` (с `X-User-Id: <coach_id>`) и падать fail-closed при отказе или недоступности `crm-service`, не затрагивая анализ собственного плана.
- [x] 3.3 Добавить тесты `agent-service` на подмену `athlete_id` без связи тренера, отказ/недоступность `crm-service` и разрешённый тренерский сценарий.

## 4. `plans-service`: защита от BOLA на `CalendarPlan` и `Mesocycle`

- [x] 4.1 Добавить проверку `or_(CalendarPlan.user_id == user_id, CalendarPlan.is_public.is_(True))` в `AppliedCalendarPlanService.apply_plan` (`services/plans-service/plans_service/services/applied_calendar_plan_service.py`).
- [x] 4.2 Добавить проверку `or_(CalendarPlan.user_id == user_id, CalendarPlan.is_public.is_(True))` в `CalendarPlanService.generate_workouts` (`services/plans-service/plans_service/services/calendar_plan_service.py`).
- [x] 4.3 Добавить `.join(Mesocycle.calendar_plan).where(or_(CalendarPlan.user_id == self.user_id, CalendarPlan.is_public.is_(True)))` в `AppliedCalendarPlanService._build_workouts_from_existing_mesocycle`.
- [x] 4.4 Добавить регрессионные тесты `plans-service` на попытку применить/прочитать чужой приватный план, инъектировать чужой приватный мезоцикл и на сохранение работы для своего и публичного плана.

## 5. Вебхуки: `owner_id`, защита `secret`, фильтрация событий и SSRF

- [x] 5.1 Добавить колонку `owner_id` (с индексом) в `WebhookSubscription` и создать Alembic-миграции в `messaging-service` и `social-service`.
- [x] 5.2 В `messaging-service/webhooks.py` и `social-service/webhooks.py` требовать аутентифицированного пользователя (`401` без него), привязывать подписки к `owner_id`, фильтровать `GET`/`DELETE`/`test-delivery` по `owner_id`, и возвращать `secret` только в `POST`-ответе (скрывая/маскируя в `GET`).
- [x] 5.3 В `webhook-dispatcher/webhook_manager.py` игнорировать подписки с `owner_id IS NULL`, не доставлять приватные посты (`scope != "public"`) чужим подпискам и фильтровать события каналов по доступу `owner_id`.
- [x] 5.4 Реализовать SSRF-валидатор `target_url` (только `https://`, порт `443`, проверка `ip.is_global` после DNS-резолвинга при создании и перед соединением, `follow_redirects=False`, лимит размера тела ответа, без возврата `str(e)` в `test-delivery`) в `messaging-service/webhooks.py`, `social-service/webhooks.py` и `webhook-dispatcher/delivery.py`.
- [x] 5.5 Добавить тесты на аутентификацию/изоляцию `owner_id`, скрытие `secret` в `GET`, фильтрацию приватных событий и бесхозных подписок, а также блокировку SSRF (`127.0.0.1`, `169.254.169.254`, приватные IP, DNS rebinding, `3xx`-редирект).

## 6. Проверка, память проекта и синхронизация specs

- [x] 6.1 Прогнать затронутые тестовые наборы, `python3 scripts/check_changed.py --worktree --list`, `ruff check` и `openspec validate --all --strict --no-interactive`.
- [x] 6.2 Обновить таблицу доказательств ниже фактическими командами, результатами и ограничениями; при необходимости зафиксировать ключевые регрессии в `docs/edge-cases/` и обновить `docs/architecture/system-map.md`.

## Verification Matrix (критерии завершения по `docs/development/change-completion.md`)

| Capability | Requirement | Scenario | Проверка (тест/команда) | Результат | Ограничения |
| --- | --- | --- | --- | --- | --- |
| `gateway-perimeter-security` | Доверенный контекст пользователя и очистка клиентских служебных заголовков | Подмена X-User-Id клиентом в запросе через gateway | `PYTHONPATH="gateway/proto_gen:gateway" uv run --package api-gateway pytest gateway/tests/test_perimeter_security.py -q` | passed (32 passed) | ASGI + mock Firebase/gRPC/httpx; без живых upstream |
| `gateway-perimeter-security` | Доверенный контекст пользователя и очистка клиентских служебных заголовков | Передача клиентского X-Internal-Secret через прокси-маршрут | `PYTHONPATH="gateway/proto_gen:gateway" uv run --package api-gateway pytest gateway/tests/test_perimeter_security.py -q` | passed (32 passed) | ASGI + recording `httpx.AsyncClient` |
| `gateway-perimeter-security` | Защита прокси-маршрутов от Path Traversal и доступа к внутренним путям | Попытка выхода к /internal/* через dot-сегменты в catch-all прокси | `PYTHONPATH="gateway/proto_gen:gateway" uv run --package api-gateway pytest gateway/tests/test_perimeter_security.py -q` | passed (32 passed) | Покрыты `..`, `%2e%2e`, `%252e%252e`, `/internal/*` |
| `gateway-perimeter-security` | Защита прокси-маршрутов от Path Traversal и доступа к внутренним путям | Разрешённый запрос внутри префикса upstream | `PYTHONPATH="gateway/proto_gen:gateway" uv run --package api-gateway pytest gateway/tests/test_perimeter_security.py -q` | passed (32 passed) | ASGI + mock upstream |
| `gateway-perimeter-security` | Запрет автоматических HTTP-редиректов при проксировании | Upstream возвращает 3xx-редирект на внешний хост | `PYTHONPATH="gateway/proto_gen:gateway" uv run --package api-gateway pytest gateway/tests/test_perimeter_security.py -q` | passed (32 passed) | Проверен `follow_redirects=False` на 307 |
| `coach-messaging-realtime` | Authenticated WebSocket connection with Firebase UID normalization | Reject valid Firebase token from a foreign Firebase project | `(cd messaging-service && ../.venv/bin/pytest -q tests/)` | passed (60 passed) | Mock `google_id_token.verify_firebase_token` |
| `coach-messaging-realtime` | Authenticated WebSocket connection with Firebase UID normalization | Fail closed when FIREBASE_PROJECT_ID is missing | `(cd messaging-service && ../.venv/bin/pytest -q tests/)` | passed (60 passed) | Unit/TestClient WS без живого Firebase |
| `agent-access-control` | Строгая проверка audience Firebase ID Token на WebSocket agent-service | Подключение с токеном из другого Firebase-проекта | `uv run --directory services/agent-service pytest tests/test_access_control.py tests/test_observability.py -q` | passed (29 passed) | Mock `verify_firebase_token`, без живого Firebase |
| `agent-access-control` | Строгая проверка audience Firebase ID Token на WebSocket agent-service | Отсутствие FIREBASE_PROJECT_ID в конфигурации | `uv run --directory services/agent-service pytest tests/test_access_control.py tests/test_observability.py -q` | passed (29 passed) | Unit/TestClient WS (`/chat/ws`, `/chat/simple` → 4401) |
| `agent-access-control` | Строгая проверка audience Firebase ID Token на WebSocket agent-service | Подключение с валидным токеном своего проекта | `uv run --directory services/agent-service pytest tests/test_access_control.py tests/test_observability.py -q` | passed (29 passed) | Mock `verify_firebase_token` с проверкой `audience` |
| `agent-access-control` | Изоляция доступа при анализе плана инструментом AI-агента | Попытка чтения чужого плана через аргумент athlete_id без связи тренера | `uv run --directory services/agent-service pytest tests/test_access_control.py tests/test_observability.py -q` | passed (29 passed) | Mock HTTP `crm-service` (`403`/`404`), без живого CRM |
| `agent-access-control` | Изоляция доступа при анализе плана инструментом AI-агента | Подтверждённый тренер анализирует план своего спортсмена | `uv run --directory services/agent-service pytest tests/test_access_control.py tests/test_observability.py -q` | passed (29 passed) | Mock `crm-service` `200` + `generate_plan_analysis` |
| `agent-access-control` | Изоляция доступа при анализе плана инструментом AI-агента | Недоступность crm-service при проверке тренерского доступа | `uv run --directory services/agent-service pytest tests/test_access_control.py tests/test_observability.py -q` | passed (29 passed) | `ConnectError`/`ReadTimeout`; анализ своего плана сохранён |
| `plan-application` | Проверка владения или публичности плана и мезоцикла при чтении и применении | Попытка применить чужой приватный план | `PYTHONPATH="services/plans-service:libs/backend-common" .venv/bin/pytest services/plans-service/tests/test_plan_access_control.py -q` | passed (7 passed) | In-memory SQLite (`aiosqlite`); 6 PG-тестов пропущены без PG |
| `plan-application` | Проверка владения или публичности плана и мезоцикла при чтении и применении | Попытка прочитать сгенерированные тренировки чужого приватного плана | `PYTHONPATH="services/plans-service:libs/backend-common" .venv/bin/pytest services/plans-service/tests/test_plan_access_control.py -q` | passed (7 passed) | In-memory SQLite (`aiosqlite`) |
| `plan-application` | Проверка владения или публичности плана и мезоцикла при чтении и применении | Попытка инъектировать чужой приватный мезоцикл через макрос | `PYTHONPATH="services/plans-service:libs/backend-common" .venv/bin/pytest services/plans-service/tests/test_plan_access_control.py -q` | passed (7 passed) | In-memory SQLite (`aiosqlite`), mock RPC |
| `plan-application` | Проверка владения или публичности плана и мезоцикла при чтении и применении | Применение собственного или публичного плана остаётся доступным | `PYTHONPATH="services/plans-service:libs/backend-common" .venv/bin/pytest services/plans-service/tests/test_plan_access_control.py -q` | passed (7 passed) | In-memory SQLite (`aiosqlite`) |
| `webhook-security` | Аутентификация, привязка к владельцу и защита секрета вебхук-подписок | Запрос управления вебхуками без аутентифицированного пользователя | `(cd messaging-service && ../.venv/bin/pytest -q tests/)` + `(cd social-service && ../.venv/bin/pytest -q test_webhooks.py ...)` | passed (60 + 56 passed) | SQLite in-memory; Alembic heads проверены, но миграция на живом PG не запускалась |
| `webhook-security` | Аутентификация, привязка к владельцу и защита секрета вебхук-подписок | Изоляция подписок между пользователями | `(cd messaging-service && ../.venv/bin/pytest -q tests/)` + `(cd social-service && ../.venv/bin/pytest -q test_webhooks.py ...)` | passed (60 + 56 passed) | SQLite in-memory |
| `webhook-security` | Аутентификация, привязка к владельцу и защита секрета вебхук-подписок | Скрытие HMAC-секрета после создания | `(cd messaging-service && ../.venv/bin/pytest -q tests/)` + `(cd social-service && ../.venv/bin/pytest -q test_webhooks.py ...)` | passed (60 + 56 passed) | SQLite in-memory |
| `webhook-security` | Запрет утечки приватных событий через вебхук-подписки | Приватный пост не доставляется по чужой подписке с пустыми фильтрами | `(cd webhook-dispatcher && PYTHONPATH=. ../.venv/bin/pytest -q tests/test_webhook_dispatcher.py)` | passed (25 passed) | Mock DB/HTTP |
| `webhook-security` | Запрет утечки приватных событий через вебхук-подписки | Бесхозная подписка без owner_id не получает событий | `(cd webhook-dispatcher && PYTHONPATH=. ../.venv/bin/pytest -q tests/test_webhook_dispatcher.py)` | passed (25 passed) | Mock DB/HTTP |
| `webhook-security` | SSRF-защита при регистрации, тестовой доставке и отправке вебхуков | Попытка зарегистрировать внутренний или metadata-адрес | `messaging-service`, `social-service`, `webhook-dispatcher` pytest suites | passed (60 + 56 + 25 passed) | Mock DNS (`getaddrinfo`) без выхода в сеть |
| `webhook-security` | SSRF-защита при регистрации, тестовой доставке и отправке вебхуков | Защита от DNS rebinding и редиректов при доставке | `messaging-service`, `social-service`, `webhook-dispatcher` pytest suites | passed (60 + 56 + 25 passed) | Mock DNS + HTTP transport (`3xx`, 64 KB cap) |

### Общие ограничения и наблюдения
- `python3 scripts/check_changed.py --worktree --list` сообщил об отсутствии настроенного safe-check маппинга для `gateway/*`, `social-service/*`, `webhook-dispatcher/*` (требует отдельной настройки `scripts/check_changed.py` перед pre-push).
- `openspec validate --all --strict --no-interactive`: **22 passed, 0 failed**.
- `uvx ruff check` по всем новым и изменённым файлам прошёл без новых нарушений (предсуществующие замечания в нетронутых строках файлов не трогались).
