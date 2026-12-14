# Proposal

## Why

Глубокий аудит безопасности бизнес-логики выявил 6 критических (P0) уязвимостей на внешнем периметре и границах доступа данных: подмена `X-User-Id` и Path Traversal до `/internal/*` в `gateway`, обход проверки `audience` в Firebase ID Token на WebSocket (`agent-service`, `messaging-service`), чтение чужих планов через AI-инструмент `analyze_plan_progress` и 3 BOLA-вектора в `plans-service`, а также отсутствие авторизации, утечка HMAC-секретов и SSRF в Webhook API и `webhook-dispatcher`. Эти дефекты напрямую нарушают принятый контракт доступа ([DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md)) и позволяют несанкционированно читать или изменять чужие персональные данные.

## What Changes

1. **Периметр и проксирование `gateway` (`gateway-perimeter-security`)**
   - **BREAKING** для клиентов, передающих `X-User-Id` напрямую в обход Firebase-токена: удалить локальные зависимости `get_current_user_id` в `gateway/gateway_app/routes/{rpe,exercises,workouts}.py` и всегда извлекать `uid` исключительно из `request.state.user["uid"]`.
   - Во всех прокси-маршрутах (`messaging`, `social`, `workouts/supplements`, `account/users` и остальных) формировать upstream-заголовки только через единый allowlist (`_forward_headers`), вырезая клиентские `X-User-Id`, `X-Internal-Secret`, `Authorization`.
   - Добавить нормализацию и валидацию path-параметров во всех catch-all прокси (`..`, `%2e`, `\`, `?`, `#`, запрет выхода за разрешённый префикс и запрет `/internal/`), а также отключить `follow_redirects=False` в `_proxy_request`.

2. **Верификация Firebase `audience` на WebSocket (`coach-messaging-realtime`, `agent-access-control`)**
   - В `messaging-service/websocket_handler.py` и `services/agent-service/agent_service/main.py` передавать `audience=firebase_project_id` непосредственно в `verify_firebase_token(...)`, проверять `aud`/`iss` и работать fail-closed при незаданном `FIREBASE_PROJECT_ID`.

3. **Контроль доступа в AI-агенте (`agent-access-control`)**
   - В `services/agent-service/agent_service/services/plan_analysis.py` запретить подстановку аргумента `athlete_id` из LLM/контекста экрана в `X-User-Id` для запросов в `plans-service` и `workouts-service`.
   - Для тренерского анализа запрашивать данные атлета только после подтверждения активной оплаченной связи (`coach_id` → `athlete_id`) через `crm-service` (либо через эндпоинты `crm-service` с `X-User-Id: <coach_id>`) и не раскрывать аргумент `athlete_id` на не-тренерских экранах.

4. **Контроль владения и публичности в `plans-service` (`plan-application`)**
   - Закрыть 3 BOLA-вектора проверкой `CalendarPlan.user_id == user_id OR CalendarPlan.is_public IS TRUE`:
     - `AppliedCalendarPlanService.apply_plan` (`POST /plans/applied-plans/apply/{plan_id}` и `apply-async/{plan_id}`);
     - `CalendarPlanService.generate_workouts` (`GET /plans/calendar-plans/{plan_id}/workouts`);
     - `AppliedCalendarPlanService._build_workouts_from_existing_mesocycle` (инъекция мезоцикла макросом `Inject_Mesocycle`).

5. **Авторизация, изоляция и SSRF-защита вебхуков (`webhook-security`)**
   - **BREAKING** для анонимных вызовов Webhook API и клиентов, читающих `secret` через `GET`:
     - Требовать аутентифицированного пользователя (`owner_id` из `X-User-Id`) на всех эндпоинтах `/messaging/webhooks/*` и `/social/webhooks/*`, добавить `owner_id` в модель `WebhookSubscription` (миграции Alembic для `messaging-service` и `social-service`) и изолировать `GET`/`DELETE`/`test-delivery` по владельцу.
     - Возвращать `secret` только один раз при создании (`POST /subscriptions`) и скрывать/маскировать его в `GET`-ответах.
     - В `webhook-dispatcher/webhook_manager.py` исключать доставку приватных постов (`scope != "public"`) и событий каналов, к которым владелец подписки не относится.
     - Внедрить единый SSRF-валидатор `target_url` (только `https://`, порт 443, запрет loopback/RFC1918/link-local/multicast/reserved IP, повторная проверка IP при соединении в `webhook-dispatcher/delivery.py` и `test-delivery`, `follow_redirects=False`), ограничить размер читаемого тела ответа и не возвращать сырые сетевые исключения (`str(e)`) в `test-delivery`.

### Non-Goals (явно вне границ этого change)

- Введение обязательной проверки `X-Internal-Secret` / mTLS на всех внутренних HTTP и gRPC портах сервисов (вынесено в отдельный последующий change по согласованию с владельцем).
- Исправление P1/P2-находок аудита: справочники `supplements`/`tags`, GDPR `account/purge`, статусы Celery-задач, `IdempotencyMiddleware`, side-channel в `GET /social/posts?scope=user`, роли в групповых каналах, `PUT /workouts/{id}` mass assignment, Outbox/CORS/WS DB pool.
- Изменение `nginx` (`edge-reverse-proxy`) — после выполнения этого change появится возможность отдельным шагом удалить проброс `X-User-Id` в Nginx.

### Согласованный объём vs открытые вопросы

- **Согласованный объём:** все 6 P0-направлений (выбрано владельцем в чате 2026-12-14); отказ от включения `X-Internal-Secret` на внутренних HTTP-портах в этот change (согласовано в чате 2026-12-14).
- **Открытые продуктовые вопросы (не фиксируются как SHALL в этом change без отдельного решения):**
  - Нужна ли отдельная административная/сервисная роль для системных (кросс-пользовательских) webhook-подписок, или достаточно user-scoped подписок в рамках этого change (в текущем предложении подписки привязаны к `owner_id` и получают только публичные или собственные события владельца).
  - Требуется ли обновление существующих записей `webhook_subscriptions` в production при добавлении `owner_id` (предлагается миграция с nullable `owner_id` и деактивацией/блокировкой бесхозных подписок до ручной привязки).

## Capabilities

### New Capabilities
- `gateway-perimeter-security`: единый доверенный проброс `X-User-Id` в `gateway`, запрет клиентских служебных заголовков, защита catch-all прокси от Path Traversal и отключение автоматических HTTP-редиректов.
- `agent-access-control`: fail-closed проверка `audience` Firebase ID Token на WebSocket `agent-service` и соблюдение границ прав доступа в инструментах AI-агента (`analyze_plan_progress`).
- `webhook-security`: аутентификация и изоляция владельца подписок вебхуков, защита HMAC-секрета, фильтрация приватных событий и SSRF-защита при регистрации, тестировании и доставке вебхуков.

### Modified Capabilities
- `coach-messaging-realtime`: уточнение требования проверки Firebase ID Token на `/messaging/ws` — обязательная проверка `audience`/`iss` по `FIREBASE_PROJECT_ID` в режиме fail-closed.
- `plan-application`: добавление требования проверки принадлежности или публичности исходного `CalendarPlan` / `Mesocycle` при применении плана, чтении сгенерированных тренировок и инъекции мезоцикла макросом.

## Impact

### Область влияния по карте возможностей (`docs/architecture/system-map.md`)

| Поле | Значение |
| --- | --- |
| Намерение | Закрыть 6 P0-уязвимостей контроля доступа, аутентификации WebSocket, Path Traversal и SSRF |
| Возможности | `IDENTITY`, `PLAN`, `AI`, `EVENTS`, `COACHING` (проверка связи тренера из `agent-service`), `RUNTIME` |
| Затронутые сервисы и файлы | `gateway` (`main.py`, `routes/{rpe,exercises,workouts,messaging,social,account,crm,plans,sessions,user_max,analytics}.py`), `libs/backend-common` (`http_client.py`), `services/agent-service` (`main.py`, `services/plan_analysis.py`, `services/screen_tools_builder.py`), `services/plans-service` (`services/applied_calendar_plan_service.py`, `services/calendar_plan_service.py`), `messaging-service` (`websocket_handler.py`, `webhooks.py`, `models.py`, `alembic/`), `social-service` (`webhooks.py`, `models.py`, `alembic/`), `webhook-dispatcher` (`webhook_manager.py`, `delivery.py`) |
| Прямые потребители | Flutter-клиент (HTTP + WS), `tg_bot`, `nginx` edge proxy, внешние webhook-получатели, `crm-service` (проверка связи тренера) |
| Семейства контрактов | **ACCESS** — применимо ([DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md)); **COMPAT** — применимо ([DEC-20261112-contract-compatibility.md](../../../docs/decisions/DEC-20261112-contract-compatibility.md): изменение контракта `X-User-Id` на gRPC-роутах `gateway`, `WebhookSubscriptionResponse` и миграция `owner_id`); **READY** — применимо ([DEC-20261112-capability-readiness-contract.md](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md): fail-closed при отсутствии `FIREBASE_PROJECT_ID` и при недоступности `crm-service` для тренерского анализа); **EVENT** — применимо частично ([DEC-20261112-event-delivery-contract.md](../../../docs/decisions/DEC-20261112-event-delivery-contract.md): фильтрация приватных событий и отказ доставки на запрещённые SSRF-адреса); **EXEC** — не применимо (политика атомарности/повторов операций не меняется); **DATA** — не применимо (семантика и единицы доменных данных не меняются) |
| Связанные решения и edge cases | Решения: [DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md), [DEC-20261112-contract-compatibility.md](../../../docs/decisions/DEC-20261112-contract-compatibility.md), [DEC-20261112-capability-readiness-contract.md](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [DEC-20261112-event-delivery-contract.md](../../../docs/decisions/DEC-20261112-event-delivery-contract.md), [DEC-20261212-coach-marketplace-model.md](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md). Edge cases: существующих записей по данным 6 P0-дефектам в `docs/edge-cases/` нет (при реализации рекомендуется зафиксировать ключевые регрессии) |
| Выпуск и миграции | Требуются Alembic-миграции в `messaging-service` и `social-service` (добавление `owner_id` в `webhook_subscriptions`). Для WebSocket (`agent-service`, `messaging-service`) обязательно наличие `FIREBASE_PROJECT_ID` в окружении |
