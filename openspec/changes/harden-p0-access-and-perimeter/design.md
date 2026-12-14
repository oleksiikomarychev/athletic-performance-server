# Design

## Context

См. мотивацию и границы в `proposal.md`. Изменение затрагивает 6 P0-уязвимостей на внешнем периметре (`gateway`), WebSocket-аутентификации (`agent-service`, `messaging-service`), инструментах AI-агента (`agent-service` → `crm-service`/`plans-service`/`workouts-service`), сервисе планов (`plans-service`) и контуре вебхуков (`messaging-service`, `social-service`, `webhook-dispatcher`).

Базовые принятые контракты:
- ACCESS: [DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md)
- COMPAT: [DEC-20261112-contract-compatibility.md](../../../docs/decisions/DEC-20261112-contract-compatibility.md)
- READY: [DEC-20261112-capability-readiness-contract.md](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md)
- EVENT: [DEC-20261112-event-delivery-contract.md](../../../docs/decisions/DEC-20261112-event-delivery-contract.md)

## Goals / Non-Goals

**Goals:**
- Исключить подмену `X-User-Id`, проброс клиентского `X-Internal-Secret`/`Authorization`, Path Traversal к `/internal/*` и SSRF через редиректы в `gateway`.
- Обеспечить fail-closed валидацию `audience`/`iss` Firebase ID Token на всех WebSocket-эндпоинтах (`agent-service`, `messaging-service`).
- Обеспечить соблюдение ACCESS в `agent-service` (`analyze_plan_progress`) и `plans-service` (`apply_plan`, `generate_workouts`, `_build_workouts_from_existing_mesocycle`).
- Закрыть Webhook API (`owner_id`, однократный возврат `secret`, фильтрация приватных событий) и внедрить SSRF-защиту в `webhooks.py` и `webhook-dispatcher`.

**Non-Goals:**
- Межсервисная аутентификация (`X-Internal-Secret` / mTLS) на всех внутренних HTTP/gRPC портах (вынесено в следующий change).
- Исправление P1/P2-дефектов (справочники `supplements`/`tags`, `account/purge`, статусы Celery-задач, `IdempotencyMiddleware`, роли каналов и т.д.).

## Decisions

### 1. Gateway: доверенный `X-User-Id`, очистка заголовков, Path Traversal и `follow_redirects=False`
- **Политика ACCESS:** инициатор определяется исключительно `request.state.user["uid"]` (установленным `FirebaseAuthMiddleware`); клиентские `X-User-Id`, `X-Internal-Secret` и `Authorization` никогда не пробрасываются в upstream.
- **Механизм:**
  - Ввести единую зависимость `get_authenticated_uid(request: Request) -> str` в `gateway/gateway_app/main.py` (или `deps.py`) и заменить ею локальные `get_current_user_id` в `routes/{rpe,exercises,workouts}.py`.
  - В `routes/{messaging,social,workouts,account}.py` заменить `dict(request.headers)` и прямое `headers=request.headers` на вызов `_forward_headers(request)` (allowlist безопасных заголовков: `Content-Type`, `Accept`, `Accept-Language`, `Idempotency-Key`, `X-Request-Id` + доверенный `X-User-Id = uid`).
  - Ввести хелпер `validate_proxy_path(raw_path: str, allowed_prefix: str) -> str`: декодировать URL-encoding, отклонять `..`, `\`, `?`, `#`, нулевые/управляющие байты, нормализовать через `posixpath.normpath`, проверять что итоговый путь не начинается с `/internal/` и остаётся внутри `allowed_prefix`. Применять во всех catch-all маршрутах и path-параметрах (`{path:path}`, `{uid}`, `{user_id}`).
  - В `_proxy_request` (`gateway/gateway_app/main.py`) и для прокси-клиента выставить `follow_redirects=False` (клиент получает `3xx` как есть без автоматического перехода со стороны `gateway`).
- **COMPAT:** Flutter-клиент и `tg_bot` уже передают `Authorization: Bearer <firebase_jwt>` на `gateway`. Потребители, рассчитывавшие на прямой `X-User-Id` без токена на gRPC-роутах `gateway`, перестанут работать (ожидаемое **BREAKING** изменение; после релиза разблокируется удаление проброса `X-User-Id` в `nginx`).

### 2. WebSocket Firebase `audience` (fail-closed)
- **Политика ACCESS + READY:** при отсутствии `FIREBASE_PROJECT_ID` в конфигурации аутентификация по Firebase-токену запрещается (fail-closed). Проверка подписи без проверки `audience` не допускается.
- **Механизм:**
  - В `services/agent-service/agent_service/main.py` и `messaging-service/websocket_handler.py`:
    - Если `not firebase_project_id`: логировать ошибку конфигурации и отклонять подключение (`4401` / `1008`).
    - Вызывать `verify_firebase_token(token, _firebase_request, audience=firebase_project_id)`.
    - Дополнительно сверять `claims.get("aud") == firebase_project_id` и `claims.get("iss") == f"https://securetoken.google.com/{firebase_project_id}"`.
- **READY:** зависимость — переменная окружения `FIREBASE_PROJECT_ID` и доступность JWKS/сертификатов Google. При сбое проверки или пустом `FIREBASE_PROJECT_ID` WebSocket-подключение отклоняется, не затрагивая HTTP healthcheck. В dev-режиме для `messaging-service` сохраняется явный флаг `WS_ALLOW_UNVERIFIED_USER_ID` (по умолчанию `false`).

### 3. AI-агент: контроль доступа в `analyze_plan_progress`
- **Политика ACCESS:** инициатор (`user_id` из верифицированного WS-токена) и владелец данных (`athlete_id`) различаются. Аргумент LLM или экранный `selection.athlete_id` сам по себе не даёт прав. При отказе подтверждения прав операция не выполняется (fail-closed).
- **Механизм:**
  - Убрать прямую подстановку `effective_user_id = str(athlete_id) if athlete_id else user_id` без проверки в `services/agent-service/agent_service/services/plan_analysis.py`.
  - На не-тренерских экранах (`active_plan`, `plan_details`) не включать `athlete_id` в схему инструмента и всегда работать строго с `user_id` сессии.
  - На экране `coach_athlete_plan` при передаче `athlete_id != user_id` предварительно проверять активную оплаченную связь в `crm-service` (с `X-User-Id: <coach_id>`) либо получать сводку/данные через тренерский эндпоинт `crm-service`, который сам вызывает `ensure_active_entitled_link`.
  - При `403`/`404` или сетевой ошибке/таймауте `crm-service` возвращать отказ доступа и не обращаться к `plans-service`/`workouts-service` с `X-User-Id: <athlete_id>`.
- **READY:** зависимость тренерского режима — доступность `crm-service`. При отказе `crm-service` анализ собственного плана (`athlete_id is None` или `athlete_id == user_id`) продолжает работать независимо.

### 4. `plans-service`: контроль владения и публичности `CalendarPlan` / `Mesocycle`
- **Политика ACCESS:** чтение структуры, применение и копирование мезоцикла разрешены только владельцу (`CalendarPlan.user_id == user_id`) или для публичных планов (`CalendarPlan.is_public IS TRUE`).
- **Механизм:**
  - `AppliedCalendarPlanService.apply_plan`: добавить `.where(or_(CalendarPlan.user_id == user_id, CalendarPlan.is_public.is_(True)))`.
  - `CalendarPlanService.generate_workouts`: добавить `.where(or_(CalendarPlan.user_id == user_id, CalendarPlan.is_public.is_(True)))`.
  - `AppliedCalendarPlanService._build_workouts_from_existing_mesocycle`: добавить `.join(Mesocycle.calendar_plan).where(or_(CalendarPlan.user_id == self.user_id, CalendarPlan.is_public.is_(True)))`.
- **COMPAT:** внешние схемы ответов не меняются; неавторизованный доступ к чужим приватным `plan_id`/`mesocycle_id` начинает возвращать `404`/`403`.

### 5. Вебхуки: `owner_id`, защита `secret`, фильтрация событий и SSRF
- **Политика ACCESS + EVENT:**
  - Каждая подписка принадлежит конкретному `owner_id`. Операции `GET`/`DELETE`/`test-delivery` доступны только владельцу.
  - `secret` возвращается в `WebhookSubscriptionCreateResponse` (только на `POST /subscriptions`); в `WebhookSubscriptionResponse` (на `GET`) поле `secret` отсутствует или заменено маскированным префиксом/признаком `has_secret: true`.
  - В `webhook-dispatcher/webhook_manager.py`:
    - Подписки с `owner_id IS NULL` игнорируются (не получают события).
    - Для `social-service` событий (`post.*`, `comment.*`, `reaction.*`): если `scope != "public"` (приватные / `followers` посты), событие не доставляется сторонним подпискам (допускается только если `owner_id == author_id`).
    - Для `messaging-service` событий (`message.*`, `channel.*`): доставляются только подпискам, чей `owner_id` является участником данного канала (или инициатором/получателем по метаданным события); события чужих каналов отбрасываются до отправки HTTP-запроса.
- **Политика SSRF-защиты (единый валидатор в `messaging-service`, `social-service`, `webhook-dispatcher`):**
  - Разрешённая схема: только `https`, разрешённый порт: `443` (явно или по умолчанию). Запрещены userinfo (`user:pass@host`) и IP-литералы не-глобальных диапазонов.
  - DNS-резолвинг через `socket.getaddrinfo`: все возвращённые IPv4/IPv6 адреса обязаны удовлетворять `ip.is_global` (отклоняются `is_private`, `is_loopback`, `is_link_local`, `is_multicast`, `is_reserved`, `is_unspecified`, включая `169.254.169.254` и IPv4-mapped IPv6 `::ffff:127.0.0.1`).
  - Проверка выполняется **дважды**: при создании подписки (`POST /subscriptions`) и непосредственно перед TCP-подключением в `delivery.py` и `test-delivery` (с закреплением проверенного IP или кастомным транспортом `httpx` для защиты от DNS rebinding) при `follow_redirects=False`.
  - Чтение ответа выполняется потоково с жёстким лимитом (например, 64 KB) или без загрузки тела; `test-delivery` при сетевой ошибке возвращает обобщённое сообщение (`"Delivery failed"`) без сырого `str(e)`.
- **COMPAT и миграция:**
  - В `messaging-service` и `social-service` добавляются Alembic-миграции: `ALTER TABLE webhook_subscriptions ADD COLUMN owner_id VARCHAR(255) NULL` + индекс по `owner_id`.
  - Существующие строки с `owner_id IS NULL` не удаляются (обратимая миграция), но не обслуживаются `webhook-dispatcher` и недоступны пользователям через `GET`/`DELETE` до ручной привязки.
  - Порядок выпуска: сначала миграции БД → обновление `webhook-dispatcher` → обновление `messaging-service` и `social-service`.

## Risks / Trade-offs

- **Отключение `follow_redirects=True` в `gateway`:** если какой-то upstream-роут FastAPI отдаёт `307 Temporary Redirect` из-за trailing slash (`/foo` → `/foo/`), клиент получит `307` напрямую (либо потребуется нормализовать trailing slash в самом `gateway` при формировании `target_url`). Проверим в тестах `gateway` для основных маршрутов.
- **Обязательность `FIREBASE_PROJECT_ID`:** окружения без этой переменной перестанут принимать WebSocket-подключения по Firebase-токену — это осознанный fail-closed компромисс; нужно проверить `.env.example` и `docker-compose.yml`.
- **Асинхронность DNS-резолвинга в SSRF-валидаторе:** `socket.getaddrinfo` блокирующий, поэтому в async-контексте его следует выполнять через `asyncio.get_running_loop().getaddrinfo(...)`.
- **Обратная совместимость `WebhookSubscriptionResponse`:** скрытие `secret` в `GET` — ломающее изменение для любых потребителей, читавших `secret` повторно (требуется сохранить `secret` на стороне клиента при создании подписки).
