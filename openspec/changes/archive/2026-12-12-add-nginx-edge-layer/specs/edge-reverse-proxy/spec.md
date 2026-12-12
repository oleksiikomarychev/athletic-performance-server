# edge-reverse-proxy Specification

## Purpose

Определяет наблюдаемое поведение прикладного reverse-proxy слоя Nginx в локальном Docker Compose стеке (`docker-compose.yml`): единую маршрутизацию HTTP API и WebSocket, сохранность прокси-контракта (заголовки, CORS, лимиты тела, длительные таймауты), защиту служебных маршрутов и секретов на внешнем периметре, а также независимую готовность при недоступности опциональных upstream-сервисов.

## ADDED Requirements

### Requirement: Единая не-ломающая маршрутизация прикладного HTTP API через edge

Nginx SHALL быть доступен на отдельном порту хоста (`NGINX_PORT`, по умолчанию `8080`) и проксировать прикладные HTTP-маршруты (`/api/v1/*`, `/payment/success`, `/payment/cancel`, `/stripe/connect/return`, `/stripe/connect/refresh`, `/docs`, `/redoc`, `/openapi.json`) в `gateway:8000` без изменения существующего прямого доступа к `gateway` на порту `8000` и без изменения прикладного кода сервисов.

#### Scenario: Обратная совместимость прямого порта gateway и работа через edge

- **WHEN** локальный стек запущен через `docker-compose.yml` и клиент обращается к `GET /api/v1/health` как через `http://localhost:8000`, так и через `http://localhost:${NGINX_PORT:-8080}`
- **THEN** оба адреса возвращают успешный ответ `200 OK` от `gateway` с идентичным телом ответа, а существующие E2E-тесты на `localhost:8000` продолжают выполняться без изменений

#### Scenario: Сохранение прокси-заголовков и корректная генерация внешних URL

- **WHEN** клиент отправляет HTTP-запрос через Nginx (включая сценарии загрузки фото профиля `POST /api/v1/profile/photo/apply` и запросы с `X-Request-ID` / `traceparent`)
- **THEN** Nginx передаёт в `gateway` заголовки `Host`, `X-Real-IP`, `X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`, а также сохраняет `X-Request-ID` (или генерирует корреляционный идентификатор при его отсутствии) и `traceparent`

#### Scenario: Отсутствие дублирования CORS-заголовков

- **WHEN** браузерный клиент отправляет preflight-запрос `OPTIONS` или CORS-запрос с заголовком `Origin` на `/api/v1/*` через Nginx
- **THEN** CORS-заголовки (`Access-Control-Allow-Origin` и связанные) возвращаются исключительно от `gateway` без дублирования со стороны Nginx

#### Scenario: Отсутствие повторного исполнения мутирующих запросов на уровне прокси

- **WHEN** upstream `gateway` возвращает ошибку или обрывает соединение при обработке мутирующего запроса (`POST`, `PUT`, `PATCH`, `DELETE`)
- **THEN** Nginx не выполняет автоматический повтор запроса к upstream и прозрачно возвращает клиенту соответствующий HTTP-статус ошибки (`502`, `503` или `504`)

### Requirement: Совместимость лимитов загрузок и длительных операций

Nginx SHALL допускать размер тела запроса не менее `30m` (настраивается переменной окружения) для поддержки загрузки GIF-медиа упражнений (лимит `exercises-service` 25MB), аватаров и импорта Hevy CSV, а также обеспечивать таймаут чтения ответа не менее `190s` для синхронного применения плана (`/api/v1/plans/applied-plans/apply/`), превышающий таймаут `gateway` (`180s`).

#### Scenario: Загрузка крупного файла в пределах лимита сервиса

- **WHEN** клиент загружает файл размером более `1MB` и не более `25MB` на `/api/v1/exercises/definitions/{id}/media/gif` (или `/media/image`, `/api/v1/profile/photo/apply`, `/api/v1/workouts/import/hevy`) через Nginx
- **THEN** Nginx не отклоняет запрос стандартным лимитом `1MB` (`413`) и передаёт тело запроса в `gateway`

#### Scenario: Превышение максимально допустимого размера тела на edge

- **WHEN** клиент отправляет запрос с телом больше настроенного `NGINX_CLIENT_MAX_BODY_SIZE` (по умолчанию `30m`)
- **THEN** Nginx отклоняет запрос со статусом `413 Payload Too Large` до полной буферизации в Python-процессе `gateway`

#### Scenario: Длительное синхронное применение тренировочного плана

- **WHEN** запрос `POST /api/v1/plans/applied-plans/apply/{plan_id}` выполняется дольше стандартных `60s`, но укладывается в таймаут `gateway` (`180s`)
- **THEN** Nginx не прерывает соединение по `60s` таймауту и дожидается ответа `gateway` в пределах `190s`

### Requirement: Динамическое проксирование WebSocket-соединений

Nginx SHALL проксировать WebSocket-соединения к `agent-service:8006` (`/chat/ws`, `/chat/simple`) и `messaging-service:8002` (`/messaging/ws`) по протоколу HTTP/1.1 с корректной передачей заголовков `Upgrade` и `Connection`, отключённой буферизацией и длительными таймаутами простоя (`>= 3600s`), используя динамическое разрешение DNS-имён upstream'ов.

#### Scenario: Успешное установление и работа WebSocket-сессии AI-агента через edge

- **WHEN** клиент инициирует WebSocket-подключение к `ws://localhost:${NGINX_PORT:-8080}/chat/ws?token=<jwt>` или `/chat/simple?token=<jwt>` при запущенном `agent-service`
- **THEN** Nginx выполняет HTTP `101 Switching Protocols` upgrade, сохраняет query-параметры и заголовки и прозрачно передаёт двунаправленные WebSocket-фреймы без разрыва по короткому HTTP-таймауту

#### Scenario: Успешное проксирование WebSocket мессенджера через edge

- **WHEN** клиент инициирует WebSocket-подключение к `ws://localhost:${NGINX_PORT:-8080}/messaging/ws` при запущенном `messaging-service`
- **THEN** Nginx выполняет WebSocket upgrade и проксирует трафик в `messaging-service:8002`

#### Scenario: Деградация при остановленном WebSocket-сервисе без влияния на REST API

- **WHEN** `agent-service` или `messaging-service` не запущен, а клиент обращается к соответствующему WebSocket-маршруту через Nginx
- **THEN** Nginx остаётся работоспособным, возвращает `502 Bad Gateway` или `503 Service Unavailable` только для недоступного WebSocket-маршрута, а запросы к `/api/v1/*` (`gateway`) продолжают обслуживаться штатно

### Requirement: Защита служебных маршрутов и внутренних секретов на внешнем периметре

Nginx SHALL блокировать внешний доступ к служебным маршрутам `/metrics` и `/internal/` (включая `/internal/users/{user_id}/purge-all`), удалять клиентский заголовок `X-Internal-Secret` перед передачей запроса в `gateway`, добавлять базовые HTTP security-заголовки и применять настраиваемое ограничение частоты запросов на уровне edge, не затрагивая внутренний доступ Prometheus к `gateway:8000/metrics` и не удаляя `X-User-Id` до миграции gRPC-роутов `gateway`.

#### Scenario: Блокировка внешнего доступа к `/metrics` и `/internal/*`

- **WHEN** внешний клиент запрашивает `GET /metrics` или `POST /internal/users/test/purge-all` через Nginx
- **THEN** Nginx отклоняет запрос со статусом `403 Forbidden` (или `404 Not Found`) без проксирования в `gateway`, в то время как внутренние запросы в сети `workout-net` к `http://gateway:8000/metrics` продолжают возвращать метрики Prometheus

#### Scenario: Очистка заголовка `X-Internal-Secret` на edge

- **WHEN** внешний клиент отправляет запрос на защищённый маршрут `/api/v1/*` через Nginx с заголовком `X-Internal-Secret` и без валидного Bearer-токена
- **THEN** Nginx очищает `X-Internal-Secret` перед отправкой в `gateway`, и `gateway` отклоняет запрос со статусом `401 Unauthorized`

#### Scenario: Защита от всплесков трафика на уровне edge

- **WHEN** один клиентский источник превышает настроенный порог частоты запросов на `/api/v1/*` (с учётом допустимого `burst`)
- **THEN** Nginx отклоняет избыточные запросы со статусом `429 Too Many Requests` до попадания нагрузки в Python-воркеры `gateway`

### Requirement: Независимая готовность и диагностика состояния Nginx

Nginx SHALL предоставлять собственный легковесный healthcheck-маршрут `GET /nginx-health` (отдельно от готовности `gateway` на `/api/v1/health`), проходить валидацию конфигурации (`nginx -t`) и запускаться без ошибок при недоступности опциональных сервисов (`agent-service`, `messaging-service`, `rustfs`).

#### Scenario: Запуск Nginx при минимальном наборе сервисов

- **WHEN** контейнер `nginx` запускается при запущенном `gateway`, но остановленных `agent-service`, `messaging-service` и `rustfs`
- **THEN** контейнер `nginx` успешно проходит проверку конфигурации, переходит в состояние `healthy` по `GET /nginx-health` (`200 OK`) и проксирует запросы к `gateway`

#### Scenario: Восстановление маршрутизации после возврата upstream

- **WHEN** ранее недоступный опциональный upstream (`agent-service`, `messaging-service` или `rustfs`) запускается после старта `nginx`
- **THEN** после истечения TTL DNS-резолвера (`<= 30s`) Nginx начинает успешно маршрутизировать трафик к этому сервису без перезапуска контейнера `nginx`
