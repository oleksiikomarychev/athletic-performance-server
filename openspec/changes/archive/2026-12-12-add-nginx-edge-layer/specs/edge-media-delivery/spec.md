# edge-media-delivery Specification

## Purpose

Определяет требования к раздаче и edge-кешированию публичных медиа-ресурсов через Nginx (аватары пользователей, изображения/GIF каталога упражнений и read-only прокси в медиа-бакет `RustFS`) с соблюдением безопасности границ бакетов и корректной инвалидации по версионированному URL.

## ADDED Requirements

### Requirement: Edge-кеширование публичных медиа из API-сервисов

Nginx SHALL кешировать успешные (`200 OK`) ответы `GET` и `HEAD` для публичных маршрутов `/api/v1/avatars/*.png` и `/api/v1/exercises/definitions/*/media/{image,gif}` в выделенной зоне `proxy_cache` с учётом пути и query-строки в ключе кеша (для корректной работы версионированных ссылок `?v=<timestamp>`), выставлять диагностический заголовок `X-Cache-Status` и никогда не кешировать мутирующие запросы (`POST`, `PUT`, `DELETE`) или ответы с ошибками аутентификации/сервера (`4xx`, `5xx`).

#### Scenario: Повторное чтение аватара и версионированная инвалидация

- **WHEN** клиент дважды запрашивает `GET /api/v1/avatars/{uid}.png?v=100` через Nginx, а затем запрашивает `GET /api/v1/avatars/{uid}.png?v=200`
- **THEN** первый запрос `v=100` обращается к `gateway` (`X-Cache-Status: MISS`), второй запрос `v=100` отдаётся из кеша Nginx (`X-Cache-Status: HIT`) без обращения к `gateway`/`accounts-service`, а запрос с новым параметром `v=200` не получает устаревший объект и обращается к upstream (`X-Cache-Status: MISS`)

#### Scenario: Разделение чтения и загрузки медиа упражнений

- **WHEN** клиент отправляет `GET /api/v1/exercises/definitions/{id}/media/gif` дважды, а также выполняет `POST /api/v1/exercises/definitions/{id}/media/gif` через Nginx
- **THEN** `GET`-запросы кешируются (`MISS` → `HIT`), тогда как `POST`-загрузка всегда передаётся в `gateway` с лимитом тела не менее `30m` и не записывается в кеш

#### Scenario: Некеширование ошибок upstream

- **WHEN** `gateway` возвращает `404 Not Found` или `500 Internal Server Error` для отсутствующего аватара или медиа упражнения
- **THEN** Nginx не сохраняет ошибочный ответ в долгосрочный медиа-кеш, позволяя последующему запросу после загрузки файла получить актуальный `200 OK`

### Requirement: Изолированный read-only прокси `/media/` в медиа-бакет RustFS

Nginx SHALL предоставлять read-only маршрут `/media/<object-key>` (только методы `GET` и `HEAD`), проксирующий запросы через динамический DNS строго в настроенный медиа-бакет RustFS (`http://rustfs:9000/${MEDIA_S3_BUCKET}/<object-key>`, по умолчанию `workout-media`), отклоняя любые модифицирующие HTTP-методы и исключая доступ к другим бакетам (включая `langfuse`) и административной консоли RustFS.

#### Scenario: Чтение объекта из медиа-бакета RustFS через `/media/`

- **WHEN** клиент запрашивает `GET /media/exercises/demo.gif` через Nginx при доступном `rustfs`
- **THEN** Nginx проксирует запрос к `http://rustfs:9000/${MEDIA_S3_BUCKET:-workout-media}/exercises/demo.gif` и возвращает ответ RustFS (включая `200 OK` для доступного объекта с кешированием или `403`/`404`, если политика бакета или отсутствие объекта запрещают чтение)

#### Scenario: Блокировка небезопасных HTTP-методов и попыток выхода за пределы медиа-бакета

- **WHEN** клиент отправляет `PUT /media/test.bin`, `POST /media/test.bin`, `DELETE /media/test.bin` или пытается обратиться к соседнему бакету через path traversal (`/media/../langfuse/events/...`)
- **THEN** модифицирующие методы отклоняются Nginx со статусом `403 Forbidden` или `405 Method Not Allowed`, а нормализованный путь не позволяет обратиться к бакету `langfuse` или другим бакетам RustFS

#### Scenario: Недоступность RustFS не нарушает работу остальных маршрутов

- **WHEN** контейнер `rustfs` остановлен, а клиент запрашивает `/media/exercises/demo.gif`
- **THEN** Nginx возвращает `502 Bad Gateway` или `503 Service Unavailable` только для `/media/*`, сохраняя полную работоспособность `/api/v1/*`, `/nginx-health` и WebSocket-маршрутов
