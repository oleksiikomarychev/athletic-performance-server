# Proposal

## Why

В текущем локальном стеке (`docker-compose.yml`) внешний прикладной трафик фрагментирован по разным портам и контейнерам: REST API и платёжные страницы Stripe идут напрямую на `gateway:8000` (Python/Uvicorn), WebSocket-сессии AI-агента — напрямую на `agent-service:8006` (`/chat/ws`, `/chat/simple`), real-time мессенджер — напрямую на `messaging-service:8012` (`/messaging/ws`), а публичные медиа (аватары из PostgreSQL `accounts-service`, GIF-файлы из `exercises-service` и новый бакет `workout-media` в `rustfs`) не имеют единого edge-слоя с кешированием, сжатием, защитой служебных путей и управлением таймаутами/лимитами. При этом сам `gateway` публикует `/metrics` и `/internal/users/{user_id}/purge-all` на том же порту и обслуживает все подключения напрямую через Python-процесс. Добавление Nginx как самостоятельного не-ломающего edge-слоя в `docker-compose.yml` даёт единую точку входа (`http://localhost:${NGINX_PORT:-8080}`), разгружает Python-сервисы на публичных медиа и сжатии, закрывает служебные маршруты на внешнем периметре и готовит проверенную конфигурацию для будущего переноса в production без единой правки прикладного Python-кода и без поломки существующих клиентов и E2E-тестов на `localhost:8000`.

## What Changes

- Добавить сервис `nginx` (`nginx:1.27-alpine`) в локальный `docker-compose.yml` на отдельном порту `${NGINX_PORT:-8080}:80` в сети `workout-net`, оставив существующий порт `gateway` (`8000:8000`) и прямые порты сервисов без изменений для полной обратной совместимости dev-потоков и E2E-тестов (`tests/e2e/`).
- Разместить декларативную конфигурацию Nginx (например, `nginx/nginx.conf`, `nginx/templates/default.conf.template`, вспомогательные include-файлы) с использованием встроенного Docker DNS (`resolver 127.0.0.11 valid=30s ipv6=off;`) и переменного `proxy_pass` для опциональных сервисов, чтобы Nginx гарантированно стартовал и обслуживал `gateway` даже когда `agent-service`, `messaging-service` или `rustfs` остановлены.
- Настроить полную прикладную маршрутизацию и не-ломающие параметры проксирования:
  - **REST API и страницы Stripe (`gateway:8000`)**: `/api/v1/*`, `/payment/success`, `/payment/cancel`, `/stripe/connect/return`, `/stripe/connect/refresh`, `/docs`, `/redoc`, `/openapi.json`; передача `Host`, `X-Real-IP`, `X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`, `X-Request-ID` (критично для генерации `photo_url` в `gateway/gateway_app/main.py` и сквозной трассировки);
  - **Лимиты тела и длительные таймауты**: `client_max_body_size 30m` (для 25MB GIF в `exercises-service`, аватаров и Hevy CSV-импорта вместо дефолтного 1MB Nginx) и выделенный `proxy_read_timeout 190s` для синхронного применения плана `/api/v1/plans/applied-plans/apply/` (в `gateway` `_PLANS_APPLY_TIMEOUT = 180s`, дефолт Nginx 60s сломал бы операцию);
  - **WebSocket-проксирование**: `/chat/ws` и `/chat/simple` → `agent-service:8006`, `/messaging/ws` → `messaging-service:8002` с корректным HTTP/1.1 Upgrade (`Upgrade`, `Connection`), отключённой буферизацией и длинными таймаутами простоя (`proxy_read_timeout 3600s`, `proxy_send_timeout 3600s`);
  - **Защита периметра без ломки кода**: блокировка `/metrics` и `/internal/` на внешнем периметре (`403`/`404`) при сохранении внутреннего скрейпинга Prometheus (`gateway:8000/metrics` в `workout-net`), очистка недоверенного заголовка `X-Internal-Secret` на edge (`proxy_set_header X-Internal-Secret "";`), security-заголовки, `gzip` для текстовых/JSON-ответов и мягкий edge rate-limiting (дополняющий per-user лимит в `gateway`). Заголовок `X-User-Id` намеренно **не** вырезается на `/api/v1/*` в этом change, так как gRPC-роуты `gateway` (`routes/rpe.py`, `routes/workouts.py`, `routes/exercises.py`) сейчас требуют его через FastAPI `Header(alias="X-User-Id")`. CORS продолжает управляться исключительно `gateway` без дублирования заголовков в Nginx;
  - **Медиа-слой и кеширование**: `proxy_cache` для публичных `GET`/`HEAD` ответов `/api/v1/avatars/*.png` (с учётом query `?v=...` в ключе кеша) и `/api/v1/exercises/definitions/*/media/{image,gif}` (без кеширования `POST`-загрузок), а также read-only прокси `/media/<key>` → `http://rustfs:9000/${MEDIA_S3_BUCKET:-workout-media}/<key>` (только `GET`/`HEAD`, без доступа к бакету `langfuse` и консоли RustFS).
- Добавить healthcheck Nginx (`GET /nginx-health` → `200 ok`), переменные в `.env.example` (`NGINX_PORT`, `NGINX_CLIENT_MAX_BODY_SIZE` и др.) и безопасную автоматическую проверку конфигурации/маршрутизации Nginx (`scripts/test_nginx_edge.py`) с регистрацией в `scripts/check_changed.py`.

### Non-Goals

- Изменение `docker-compose.prod.yml`, конфигурации Coolify/Traefik или настройка TLS/Certbot в рамках этого change (владельцем выбран локальный `docker-compose.yml`; при этом структура конфигов проектируется готовой к последующему переносу за Coolify/Traefik без переписывания).
- Изменение прикладного Python-кода `gateway` или микросервисов (включая рефакторинг `Header(alias="X-User-Id")` в gRPC-роутах `gateway`, перенос проверки JWT для `/messaging/ws` или изменение `gateway/Dockerfile`).
- Проксирование внутренних инструментов мониторинга и наблюдаемости (`Grafana`, `Prometheus`, `Langfuse`, `Kafka UI`, консоль `RustFS`) через Nginx.
- Закрытие прямого порта `gateway:8000` в локальном `docker-compose.yml` или перенаправление существующих E2E-тестов с `8000` по умолчанию.
- Настройка публичной анонимной политики бакета `workout-media` в `rustfs-init` без отдельного продуктового решения по приватности пользовательских медиа (Nginx проксирует ответ RustFS как есть, включая `403`, если бакет приватен).

### Согласованный объём vs предложения и открытые продуктовые вопросы

**Согласовано владельцем в этом запросе:**
- Область развёртывания: только локальный `docker-compose.yml` (без изменения `docker-compose.prod.yml`).
- Объём маршрутизации: полный прикладной edge (`gateway` API + WebSocket `agent-service`/`messaging-service` через динамический DNS + кеш публичных медиа и read-only `/media/` в RustFS).
- Публикация портов: Nginx на отдельном порту (`${NGINX_PORT:-8080}`), порт `gateway:8000` сохранён для dev/E2E.
- Ограничение: не ломать существующий код и контракты сервисов.

**Предложения и открытые вопросы (не оформляются как принятые продуктовые решения до подтверждения):**
1. **Публичность бакета `workout-media` в RustFS:** `rustfs-init` сейчас создаёт бакет `workout-media` без публичной политики чтения; до явного решения владельца по модели доступа к объектам в `workout-media` (публичные ассеты упражнений vs персональные файлы) политика бакета в `rustfs-init` не меняется, а `/media/` работает как read-only шлюз к тому, что разрешено политикой RustFS.
2. **Аутентификация `/messaging/ws` перед будущим выходом в production:** при анализе кода выявлено, что `messaging-service/websocket_handler.py` принимает `user_id` из query или `X-User-Id` без проверки Firebase JWT (в отличие от `agent-service`, который проверяет `token`). В локальном `docker-compose.yml` маршрут `/messaging/ws` проксируется без ломки текущего поведения, но перед публикацией в `docker-compose.prod.yml` потребуется отдельный ACCESS-change (JWT-проверка в `messaging-service` или `auth_request` через `gateway`).
3. **Зависимость gRPC-роутов `gateway` от клиентского `X-User-Id`:** выявлено, что `gateway/gateway_app/routes/{rpe,workouts,exercises}.py` читают `X-User-Id` напрямую из заголовка входящего запроса. До их перевода на `request.state.user["uid"]` (отдельный change) Nginx не удаляет `X-User-Id`, чтобы не сломать существующие вызовы.
4. **Числовые пороги edge rate-limiting и TTL медиа-кеша:** в `design.md` предложены щадящие значения по умолчанию (например, `20 req/s` с `burst=60 nodelay` на IP для API, кеш аватаров 1h / GIF 24h), которые можно скорректировать при ревью перед `apply`.

## Capabilities

### New Capabilities

- `edge-reverse-proxy`: Единый прикладной reverse-proxy слой на базе Nginx в `docker-compose.yml`, обеспечивающий маршрутизацию HTTP API (`gateway`), WebSocket (`agent-service`, `messaging-service` через динамический DNS), сохранность прокси-заголовков, таймаутов длительных операций, лимитов загрузок, отсутствие дублирования CORS, базовую защиту периметра (блокировка `/metrics` и `/internal/*`, очистка `X-Internal-Secret`, edge rate-limit) и полную обратную совместимость локального `gateway:8000`.
- `edge-media-delivery`: Кеширование публичных медиа-ответов (`GET`/`HEAD` для аватаров и медиа упражнений) и ограниченный read-only прокси `/media/` в выделенный медиа-бакет `RustFS` с изоляцией от остальных бакетов и административных портов.

### Modified Capabilities

Нет (существующие specs `plan-application`, `plan-schedule-changes`, `applied-plan-mass-edit` не изменяют своих продуктовых требований).

## Impact

- **Область на карте возможностей** ([system-map.md](../../../docs/architecture/system-map.md)):
  - `RUNTIME / запуск, конфигурация и очереди` (`docker-compose.yml`, `.env.example`, новая директория `nginx/`): новый контейнер `nginx`, шаблоны конфигурации, кеш-том и healthcheck.
  - `IDENTITY / аккаунты и доступ` (внешняя граница `gateway` / `messaging-service`): блокировка `/internal/*` и `/metrics`, очистка `X-Internal-Secret` на edge; задокументированы существующие ограничения `X-User-Id` и `/messaging/ws`.
  - `AI / контекст и действия агента` и `EVENTS / social, messaging, webhooks`: единый вход для WebSocket `/chat/ws`, `/chat/simple`, `/messaging/ws` без изменения внутренних протоколов.
  - `EXERCISES / каталог и экземпляры` и `CLIENT / Flutter и Telegram`: сохранение лимитов загрузки 25MB GIF и кеширование публичных медиа; существующие клиенты на `:8000` не затронуты, новые/мигрирующие могут использовать единый порт `:${NGINX_PORT:-8080}`.
  - `DELIVERY / тесты и выпуск`: добавление `scripts/test_nginx_edge.py` и маппинга `nginx/` в `scripts/check_changed.py`.
- **Прямые потребители и границы**:
  - Локальные клиенты (Flutter, curl, Postman, `tests/e2e/`): `http://localhost:8000` остаётся полностью рабочим; `http://localhost:${NGINX_PORT:-8080}` становится единой точкой входа для REST + WebSocket + медиа.
  - `gateway:8000`: получает запросы от `nginx` с корректными `Host`, `X-Forwarded-Proto`, `X-Forwarded-Host`, `X-Forwarded-For`, `X-Real-IP`, `X-Request-ID`; его `photo_url` и CORS продолжают работать штатно.
  - `agent-service:8006`, `messaging-service:8002`, `rustfs:9000`: опциональные upstream'ы, резолвятся динамически через Docker DNS, не блокируют старт `nginx`.
  - `prometheus:9090`: продолжает скрейпить `gateway:8000/metrics` и остальные сервисы напрямую по внутренней сети `workout-net`.
- **Связанные решения и edge cases**:
  - [DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md) (ACCESS): блокировка `/internal/*` и `/metrics` на edge, очистка `X-Internal-Secret`, изоляция `/media/` только в `workout-media`, явная фиксация ограничений `X-User-Id` и `/messaging/ws` без расширения прав.
  - [DEC-20261112-capability-readiness-contract.md](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md) (READY): независимость старта и работы `nginx` от опциональных upstream'ов (`agent-service`, `messaging-service`, `rustfs`), корректная деградация (`502`/`503`) только для недоступного upstream, явный healthcheck `/nginx-health`.
  - [DEC-20261112-contract-compatibility.md](../../../docs/decisions/DEC-20261112-contract-compatibility.md) (COMPAT): нулевые breaking changes для `gateway:8000`, E2E-тестов, 25MB GIF-загрузок, 180s синхронного применения плана, Stripe-коллбэков и CORS.
  - [DEC-20261112-operation-execution-contract.md](../../../docs/decisions/DEC-20261112-operation-execution-contract.md) (EXEC): отсутствие небезопасных автоматических ретраев `POST`/`PUT`/`PATCH`/`DELETE` в Nginx (`proxy_next_upstream off` для мутаций), прозрачный проброс ошибок upstream без ложного успеха.
  - Связанные наблюдения из `system-map.md`: OBS-06 (readiness), OBS-07 (разделение `docker-compose.yml` и `docker-compose.prod.yml`). Отдельных edge cases по Nginx в `docs/edge-cases/` нет.
- **Применимость шести семейств контрактов**:
  - **ACCESS**: применимо — закрытие `/internal/*` и `/metrics` на edge, удаление `X-Internal-Secret`, изоляция `/media/` от бакета `langfuse` и write-методов, сохранение границ без расширения прав.
  - **READY**: применимо — динамический DNS-резолвинг опциональных сервисов, изоляция отказов отдельных upstream'ов, разделение liveness Nginx (`/nginx-health`) и готовности `gateway` (`/api/v1/health`).
  - **COMPAT**: применимо — полная обратная совместимость `gateway:8000`, E2E, CORS, WebSocket-протоколов, лимитов загрузок (`30m` >= 25MB) и длинных таймаутов (`190s` > 180s).
  - **EXEC**: применимо — запрет повторной отправки мутирующих запросов на уровне прокси, корректная передача кодов ответа и таймаутов upstream.
  - **DATA**: не применимо напрямую — Nginx не изменяет доменную семантику или схемы данных (только транспортное gzip-сжатие и кеширование байтов публичных медиа с учётом query-версии `?v=`).
  - **EVENT**: не применимо — Nginx не участвует в Redis streams, outbox, webhook-dispatcher или CDC-пайплайне (WebSocket-фреймы проксируются прозрачно без буферизации).
