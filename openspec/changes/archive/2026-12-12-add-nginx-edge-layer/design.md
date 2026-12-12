# Design: Nginx Edge Reverse Proxy & Media Delivery Layer

## Context

В локальном `docker-compose.yml` все микросервисы работают в общей bridge-сети `workout-net`, но внешние точки входа разнесены по разным портам хоста:
- `gateway:8000` (публикуется как `8000:8000`) — REST API `/api/v1/*`, HTML-страницы возврата Stripe (`/payment/success`, `/payment/cancel`, `/stripe/connect/return`, `/stripe/connect/refresh`), Swagger/OpenAPI (`/docs`, `/redoc`, `/openapi.json`), публичные аватары (`/api/v1/avatars/{uid}.png`), медиа упражнений (`/api/v1/exercises/definitions/{id}/media/{image,gif}`), а также служебные `/metrics` и `/internal/users/{user_id}/purge-all`.
- `agent-service:8006` (`8006:8006`) — WebSocket-сессии `/chat/ws` и `/chat/simple` с самостоятельной верификацией Firebase JWT из query-параметра `token`.
- `messaging-service:8002` (`8012:8002`) — WebSocket `/messaging/ws` (принимает `user_id` из query или `X-User-Id`).
- `rustfs:9000` (`127.0.0.1:9090:9000`) — локальное S3-хранилище с бакетами `langfuse` и `workout-media` (`MEDIA_S3_BUCKET`).

По коду `gateway` и микросервисов установлены критические ограничения, которые Nginx **обязан** учитывать, чтобы не сломать существующее поведение:
1. **Загрузки до 25MB**: `services/exercises-service/exercises_service/routers/exercise_definition_router.py` разрешает GIF до `25 * 1024 * 1024` байт; также присутствуют загрузки PNG-аватаров (`POST /api/v1/profile/photo/apply`) и Hevy CSV (`POST /api/v1/workouts/import/hevy`). Дефолт Nginx `client_max_body_size 1m` сломал бы загрузки.
2. **Длинные таймауты**: `gateway/gateway_app/routes/plans.py` задаёт `_PLANS_APPLY_TIMEOUT = 180.0` для `POST /api/v1/plans/applied-plans/apply/{plan_id}`. Дефолт Nginx `proxy_read_timeout 60s` преждевременно обрывал бы ответ с `504`.
3. **Заголовки для генерации URL**: `gateway/gateway_app/main.py` (`apply_profile_photo`) строит публичный `photo_url` из `X-Forwarded-Proto` и `X-Forwarded-Host` (fallback `Host`).
4. **Владение CORS**: `gateway` подключает `CORSMiddleware` через `configure_cors_from_env(app)` (outermost middleware). Повторная вставка `Access-Control-Allow-Origin` в Nginx вызвала бы ошибку браузера из-за дублирующихся заголовков.
5. **Ограничение `X-User-Id` в gRPC-роутах `gateway`**: `gateway/gateway_app/routes/{rpe,workouts,exercises}.py` читают `X-User-Id` через `Header(alias="X-User-Id")` на входящем запросе. Удалять `X-User-Id` на уровне Nginx без изменения Python-кода нельзя.
6. **Опциональные контейнеры**: часть сервисов (`agent-service`, `messaging-service`, `rustfs`) может не запускаться при минимальной локальной разработке. Статический блок `upstream` для них привёл бы к падению `nginx` при старте (`host not found in upstream`).

## Goals / Non-Goals

**Goals:**
- Добавить Nginx (`nginx:1.27-alpine`) в `docker-compose.yml` на отдельном порту `${NGINX_PORT:-8080}:80` без изменения кода сервисов и без нарушения работы `localhost:8000` и `tests/e2e/`.
- Объединить за одним edge-адресом REST API (`gateway`), WebSocket (`agent-service`, `messaging-service`), кеш публичных медиа и read-only `/media/` в `rustfs/${MEDIA_S3_BUCKET:-workout-media}`.
- Закрыть внешние векторы на периметре edge: `/metrics`, `/internal/*`, клиентский `X-Internal-Secret`, write-методы и чужие бакеты в `/media/`.
- Спроектировать шаблонизированную конфигурацию (`envsubst` стандартного entrypoint `nginx:1.27-alpine`), готовую к последующему переносу в `docker-compose.prod.yml` за Coolify/Traefik.
- Обеспечить воспроизводимую автоматическую проверку конфигурации и поведения (`scripts/test_nginx_edge.py` + регистрация в `scripts/check_changed.py`).

**Non-Goals:**
- Изменение `docker-compose.prod.yml` и настройка TLS/Certbot.
- Изменение Python-кода `gateway`, `agent-service`, `messaging-service`, `exercises-service`, `accounts-service`.
- Проксирование UI мониторинга/observability (`Grafana`, `Prometheus`, `Langfuse`, `Kafka UI`, консоль `RustFS`).
- Изменение политики доступа бакета `workout-media` в `rustfs-init`.

## Architecture Overview

```mermaid
flowchart LR
    Client["Client / Flutter / curl"] -->|":8080 (new unified edge)"| Nginx["nginx (nginx:1.27-alpine)"]
    E2E["Existing dev & E2E tests"] -->|":8000 (unchanged)"| GW

    subgraph net["workout-net (Docker DNS 127.0.0.11)"]
        Nginx -->|"/api/v1/*, /payment/*, /stripe/connect/*, /docs"| GW["gateway:8000"]
        Nginx -->|"GET/HEAD media proxy_cache"| GW
        Nginx -->|"WS /chat/ws, /chat/simple (dynamic DNS)"| Agent["agent-service:8006"]
        Nginx -->|"WS /messaging/ws (dynamic DNS)"| Msg["messaging-service:8002"]
        Nginx -->|"GET/HEAD /media/* (dynamic DNS)"| RustFS["rustfs:9000/workout-media/*"]
        Nginx -.->|"403/404 deny"| Blocked["/metrics, /internal/*"]
        Prom["prometheus:9090"] -->|"direct internal scrape"| GW
    end
```

## Decisions

### 1. Структура конфигурации и шаблонизация (`nginx/`)

Выбрана отдельная корневая директория `nginx/` с использованием встроенного механизма шаблонов официального образа `nginx:1.27-alpine` (`/etc/nginx/templates/*.template` → `envsubst` при старте контейнера в `/etc/nginx/conf.d/`):
- `nginx/nginx.conf` — глобальные настройки (`worker_processes auto`, `server_tokens off`, structured/access log с `$request_id`, `upstream_addr`, `upstream_status`, `upstream_response_time`, `upstream_cache_status`, `gzip`, `proxy_cache_path` для медиа, `limit_req_zone` для edge rate-limit, `map` для WebSocket `Connection` upgrade и `X-Forwarded-Proto`/`X-Forwarded-Host`).
- `nginx/templates/default.conf.template` — основной `server` блок на порту `80`, использующий переменные окружения с безопасными дефолтами (`NGINX_CLIENT_MAX_BODY_SIZE`, `NGINX_GATEWAY_UPSTREAM`, `NGINX_AGENT_UPSTREAM`, `NGINX_MESSAGING_UPSTREAM`, `NGINX_RUSTFS_UPSTREAM`, `MEDIA_S3_BUCKET`).
- `nginx/includes/proxy_common.conf` — общие прокси-заголовки (`Host`, `X-Real-IP`, `X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`, `X-Request-ID`, очистка `X-Internal-Secret`, HTTP/1.1 keepalive).
- `nginx/includes/security_headers.conf` — базовые заголовки (`X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy: strict-origin-when-cross-origin`) с учётом HTML-страниц Stripe и Swagger UI (не используем жёсткий `CSP`, который сломал бы inline-скрипты Swagger `/docs` или встроенные стили `/payment/success`).

**Альтернатива:** собирать собственный Dockerfile для Nginx. Отклонена для локального слоя: официальный `nginx:1.27-alpine` + bind-mount read-only конфигов (`:ro`) не требует сборки образа и обновления CI `publish-images.yml`, а в будущем при переносе в Coolify/prod легко оборачивается в тонкий Dockerfile из тех же файлов.

### 2. Динамический DNS для всех опциональных upstream'ов (READY)

Согласно [DEC-20261112-capability-readiness-contract.md](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), работающий Nginx не должен падать при недоступности опциональных сервисов, а отказ одной зависимости должен ограничиваться только её маршрутами:
- В `server` задаётся `resolver 127.0.0.11 valid=30s ipv6=off;` и `resolver_timeout 5s;`.
- Для `agent-service`, `messaging-service`, `rustfs` (и опционально `gateway` через переменную `set $gateway_upstream http://gateway:8000;` либо keepalive-upstream, см. ниже) используется `set $..._upstream ...; proxy_pass $..._upstream$request_uri;` (или корректный rewrite для `/media/`).
- **Важный нюанс Nginx**: когда в `proxy_pass` используется переменная с путём, Nginx не подставляет URI автоматически так же, как со статическим upstream — поэтому для `gateway`, `agent`, `messaging` используется `proxy_pass $upstream;` (передаёт оригинальный `$request_uri` целиком, когда в переменной только `http://host:port` без trailing slash!), а для `/media/` — `rewrite ^/media/(.*)$ /${MEDIA_S3_BUCKET}/$1 break; proxy_pass $rustfs_upstream;`. Это исключает двойное декодирование URL и path-traversal ошибки.
- Использование переменного `$gateway_upstream` также позволяет контейнеру `nginx` стартовать даже до полной инициализации DNS `gateway` (и пере-резолвить IP `gateway` при его пересоздании `docker compose up -d --force-recreate gateway` без перезапуска `nginx`!).
- **Режимы готовности**:
  - `nginx` liveness: `GET /nginx-health` (возвращает `200 text/plain "ok"` локально в Nginx, используется в Docker `healthcheck` контейнера `nginx`).
  - `gateway` readiness через edge: `GET /api/v1/health` проксируется в `gateway:8000`.
  - Деградация: при остановленном `agent-service` / `messaging-service` / `rustfs` их маршруты возвращают `502`/`503`, а `GET /nginx-health` и `/api/v1/*` продолжают работать.

### 3. Прокси-заголовки, сохранение `X-Forwarded-*` и совместимость с будущим Coolify/Traefik (COMPAT)

Через `map` в `nginx.conf` формируются `$proxy_x_forwarded_proto` и `$proxy_x_forwarded_host`:
- Если запрос пришёл напрямую в локальный Nginx (нет входящего `X-Forwarded-Proto` / `X-Forwarded-Host`), подставляются `$scheme` и `$http_host` (включая порт `:8080`, чтобы `gateway` в `apply_profile_photo` сформировал `http://localhost:8080/api/v1/avatars/{uid}.png?v=...`).
- Если в будущем Nginx встанет за Coolify/Traefik, сохранённые `X-Forwarded-Proto` (`https`) и `X-Forwarded-Host` (боевой домен) будут проброшены дальше без перезаписи на внутренний `http` / `nginx`.
- Корреляционный ID: `map $http_x_request_id $req_id { default $http_x_request_id; "" $request_id; }` → передаётся как `X-Request-ID` в upstream и возвращается в логах Nginx (без конфликта с `CorrelationIdMiddleware` в `gateway`).
- **CORS**: Nginx не добавляет и не переписывает `Access-Control-*` заголовки — ими единолично управляет `gateway`.

### 4. Таймауты, лимиты тела и политика отказов (EXEC & COMPAT)

Политика отказов (отдельно от механизма реализации) согласно [DEC-20261112-operation-execution-contract.md](../../../docs/decisions/DEC-20261112-operation-execution-contract.md) и [DEC-20261112-contract-compatibility.md](../../../docs/decisions/DEC-20261112-contract-compatibility.md):
- **Политика отсутствия скрытых повторов мутаций**: для прокси-маршрутов отключаются автоматические ретраи `proxy_next_upstream off;` (либо в одноузловой конфигурации upstream ретрай невозможен, но явное `proxy_next_upstream off;` гарантирует, что даже при будущем добавлении реплик `POST`/`PUT`/`PATCH`/`DELETE` никогда не выполнятся дважды на уровне Nginx).
- **Размеры тела**: `client_max_body_size ${NGINX_CLIENT_MAX_BODY_SIZE};` (по умолчанию `30m`), что покрывает `25MB` GIF + multipart overhead в `exercises-service`, аватары и Hevy CSV, одновременно отсекая чрезмерные полезные нагрузки на edge до Python.
- **Матрица таймаутов**:
  - Обычный API (`/api/v1/*`, `/payment/*`, `/stripe/connect/*`, `/docs`, `/redoc`, `/openapi.json`): `proxy_connect_timeout 10s`, `proxy_send_timeout 65s`, `proxy_read_timeout 65s` (покрывает `_DEFAULT_PROXY_TIMEOUT = 45s` и `60s` для Hevy CSV / account purge).
  - Синхронное применение плана (`location ~ ^/api/v1/plans/applied-plans/apply/`): `proxy_read_timeout 190s`, `proxy_send_timeout 190s` (превышает `_PLANS_APPLY_TIMEOUT = 180s` в `gateway`).
  - WebSocket (`/chat/ws`, `/chat/simple`, `/messaging/ws`): `proxy_http_version 1.1`, `proxy_set_header Upgrade $http_upgrade`, `proxy_set_header Connection $connection_upgrade`, `proxy_buffering off`, `proxy_read_timeout 3600s`, `proxy_send_timeout 3600s`.
- **Обработка ошибок upstream**: `proxy_intercept_errors off;` — все прикладные `4xx`/`5xx` JSON-ответы `gateway` (FastAPI `{"detail": ...}`) и заголовки `Retry-After` проходят к клиенту без искажения.

### 5. Безопасность периметра и границы полномочий (ACCESS)

Согласно [DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md):
- **Инициатор и граница**: внешний HTTP/WS-клиент, обращающийся к edge-порту Nginx, считается недоверенным внешним инициатором.
- **Закрываемые поверхности**:
  - `location = /metrics` и `location ^~ /internal/` → немедленный `return 403;` (или `404`), без обращения к `gateway`. Prometheus внутри `workout-net` продолжает скрейпить `gateway:8000/metrics` напрямую.
  - `proxy_set_header X-Internal-Secret "";` во всех `location`, проксирующих в `gateway` — исключает обход `FirebaseAuthMiddleware` через публичный edge.
  - Edge rate-limiting: зона `limit_req_zone $binary_remote_addr zone=api_edge:10m rate=20r/s;` (с `burst=60 nodelay`, статус `limit_req_status 429`) на `/api/v1/*` и отдельная мягкая зона для медиа (`rate=50r/s`, `burst=100 nodelay`), без блокировки `OPTIONS` preflight (или через `$limit_key` map, возвращающий пустую строку для `OPTIONS`). Пороги вынесены в переменные/комментарии и являются **предложением** на ревью.
- **Явно зафиксированные ограничения (не ломаем код в этом change)**:
  - `X-User-Id` **не** очищается на `/api/v1/*`, так как `gateway/gateway_app/routes/{rpe,workouts,exercises}.py` читают его напрямую из входящего заголовка; удаление сломало бы эти маршруты.
  - `/messaging/ws` проксируется в `messaging-service:8002` в локальном dev-режиме без дополнительной JWT-проверки (как и текущий порт `8012`), но в `proposal.md` и `design.md` это явно зафиксировано как блокер перед публикацией `/messaging/ws` в production.

### 6. Медиа-кеширование и read-only `/media/` (edge-media-delivery)

- Выделена файловая зона кеша в `nginx.conf`:
  `proxy_cache_path /var/cache/nginx/media levels=1:2 keys_zone=media_cache:10m max_size=256m inactive=24h use_temp_path=off;`
  подключённая через Docker volume `nginx_cache:/var/cache/nginx`.
- **Публичные аватары (`location ~ ^/api/v1/avatars/[^/]+\.png$`)**:
  - `proxy_cache media_cache;`, `proxy_cache_methods GET HEAD;`, `proxy_cache_key "$scheme$proxy_host$request_uri";` (включает query `?v=<timestamp>`!).
  - `proxy_cache_valid 200 1h;`, `proxy_cache_valid 404 30s;` (либо без кеширования `404` — выбираем **не кешировать `404`/`5xx`**, чтобы загрузка аватара сразу становилась видимой!).
  - `proxy_ignore_headers Set-Cookie;` не требуется для чужих auth-запросов, т.к. маршрут публичный; `proxy_cache_use_stale error timeout updating http_500 http_502 http_503 http_504;`, `proxy_cache_lock on;`, `add_header X-Cache-Status $upstream_cache_status always;` (добавлять security headers в том же блоке, т.к. `add_header` в `location` сбрасывает наследование `add_header` из `server`!).
- **Медиа упражнений (`location ~ ^/api/v1/exercises/definitions/[0-9]+/media/(image|gif)$`)**:
  - `proxy_cache media_cache;`, `proxy_cache_methods GET HEAD;` — `POST`-загрузки автоматически обходят кеш (`proxy_cache_bypass` для non-GET/HEAD работает нативно через `proxy_cache_methods`), сохраняя `client_max_body_size ${NGINX_CLIENT_MAX_BODY_SIZE}`.
  - `proxy_cache_valid 200 ${NGINX_EXERCISE_MEDIA_CACHE_TTL};` (по умолчанию `10m`, ошибки `4xx`/`5xx` не кешируются).
- **Read-only `/media/` → RustFS (`location ^~ /media/`)**:
  - `limit_except GET HEAD { deny all; }` (или `if ($request_method !~ ^(GET|HEAD)$) { return 405; }`) — строгий запрет `PUT`/`POST`/`DELETE`.
  - Защита от path traversal: Nginx нормализует `..` в URI до сопоставления `location`, поэтому `/media/../langfuse/x` нормализуется в `/langfuse/x` и НЕ попадёт в `location ^~ /media/` (а уйдёт в `location /` → `404`). Дополнительно в `location ^~ /media/` выполняется `rewrite ^/media/(.*)$ /${MEDIA_S3_BUCKET}/$1 break;`, а `proxy_set_header Authorization "";` (опционально) не требуется, но заголовки `X-Internal-Secret` очищаются.
  - Кеширование `200` на `1h` в `media_cache` (ответы `403`/`404` от RustFS не кешируются).
  - **Внимание к политике бакета**: в этом change `rustfs-init` не меняется; если бакет `workout-media` приватен, RustFS вернёт `403`, и Nginx прозрачно передаст его клиенту.

### 7. План совместимости потребителей и отката (COMPAT)

- **Потребители**:
  - Локальный Flutter / разработчик: существующие настройки на `http://localhost:8000`, `ws://localhost:8006`, `ws://localhost:8012` остаются полностью рабочими. Переход на единый `http://localhost:8080` / `ws://localhost:8080` — добровольный и постепенный.
  - `tests/e2e/`: переменная `GATEWAY_BASE_URL` по умолчанию `http://localhost:8000` не меняется; E2E с `X-Internal-Secret` продолжают работать через `:8000`.
  - `prometheus`: внутренний target `gateway:8000` в `prometheus.yml` не меняется.
  - `docker-compose.prod.yml`: не затрагивается в этом change.
- **Восстановление/откат**: остановка или удаление сервиса `nginx` в `docker-compose.yml` полностью возвращает прежнюю топологию без миграций БД, схем или клиентских правок.

## Risks / Trade-offs

- **Наследование `add_header` в Nginx**: если в `location` добавить `add_header X-Cache-Status ...`, Nginx перестанет наследовать `add_header` из `server`. **Митигация:** вынести security-заголовки в `nginx/includes/security_headers.conf` и подключать его явно в каждом `location`, где используется собственный `add_header`.
- **Повторное сжатие или буферизация WebSocket / бинарных медиа**: `gzip` должен сжимать только текстовые/JSON/SVG MIME-типы (не `image/png`, `image/gif`), а для WebSocket обязательно `proxy_buffering off;`. **Митигация:** явный белый список `gzip_types` и отключение буферизации в WS-локациях.
- **Устаревание кеша медиа упражнений при перезаписи по тому же URL**: в отличие от аватаров (которые используют `?v=<timestamp>`), URL GIF упражнения `/api/v1/exercises/definitions/{id}/media/gif` не содержит версии в query. При перезаписи GIF поверх того же ID старый GIF может оставаться в кеше Nginx до истечения TTL (например, 24h или меньше). **Митигация:** выбрать разумный dev-TTL (например, `10m` для `/exercises/definitions/*/media/*`, настраиваемый через env `NGINX_EXERCISE_MEDIA_CACHE_TTL`, и `1h` для версионированных аватаров) и явно зафиксировать этот компромисс.
- **Конфликт порта `NGINX_PORT` на хосте разработчика**: если порт `8080` занят другим процессом. **Митигация:** порт параметризован через `${NGINX_PORT:-8080}` в `docker-compose.yml` и `.env.example`.
- **Безопасность `/messaging/ws` и `X-User-Id` при будущем переносе в prod**: остаётся за рамками этого change; перед переносом в `docker-compose.prod.yml` потребуется закрыть оба пункта отдельным ACCESS-change.
