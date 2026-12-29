# Spec Delta

## Purpose

Определяет наблюдаемое поведение хранения, загрузки и раздачи превью-изображений (`image_url`) и GIF-анимаций (`gif_url`) для определений упражнений в `exercises-service` и их проксирования через `gateway` в соответствии с требованиями edge-кеширования (`edge-media-delivery`).

## ADDED Requirements

### Requirement: Раздача превью-изображения и GIF-анимации упражнения

`exercises-service` SHALL предоставлять эндпоинты `GET /exercises/definitions/{id}/media/image` и `GET /exercises/definitions/{id}/media/gif` (проксируемые через публичные маршруты `gateway` `/api/v1/exercises/definitions/{id}/media/{image,gif}`), возвращающие сохранённые файлы с корректным `Content-Type` (`image/jpeg`, `image/png`, `image/webp` для превью; `image/gif` для анимации), `Cache-Control: public, max-age=86400` и `ETag`, а при отсутствии файла MUST возвращать `404 Not Found`.

#### Scenario: Получение превью и GIF-анимации для упражнения с обоими медиа

- **WHEN** клиент запрашивает `GET /api/v1/exercises/definitions/{id}/media/image` и `GET /api/v1/exercises/definitions/{id}/media/gif` без заголовка `Authorization` для упражнения, у которого загружены превью `.jpg` и анимация `.gif`
- **THEN** `gateway` проксирует оба запроса в `exercises-service` и возвращает `200 OK` с `Content-Type: image/jpeg` (для `/media/image`) и `Content-Type: image/gif` (для `/media/gif`) и заголовком `Cache-Control: public, max-age=86400`

#### Scenario: Отсутствующий медиафайл возвращает 404

- **WHEN** клиент запрашивает `GET /exercises/definitions/{id}/media/image` или `/media/gif` для несуществующего упражнения либо упражнения без сохранённого файла на диске
- **THEN** сервис возвращает `404 Not Found` без кеширующих заголовков

### Requirement: Независимая загрузка превью и GIF без взаимного затирания

Эндпоинты `POST /exercises/definitions/{id}/media/image` и `POST /exercises/definitions/{id}/media/gif` SHALL обновлять только соответствующее поле (`image_url` либо `gif_url`) и MUST сохранять существующее значение второго медиаполя. Загрузка превью MUST принимать форматы `JPEG`, `PNG` и `WebP` (по сигнатуре байтов и размеру), а загрузка GIF MUST принимать только валидный `GIF87a`/`GIF89a`.

#### Scenario: Последовательная загрузка превью и GIF сохраняет оба URL

- **WHEN** клиент загружает валидный JPEG через `POST /exercises/definitions/{id}/media/image`, а затем валидный GIF через `POST /exercises/definitions/{id}/media/gif`
- **THEN** после второго запроса карточка упражнения содержит оба непустых поля: `image_url = "/exercises/definitions/{id}/media/image"` и `gif_url = "/exercises/definitions/{id}/media/gif"`, и оба файла доступны по `GET`

#### Scenario: Отклонение некорректного формата превью

- **WHEN** клиент отправляет текстовый или повреждённый файл на `POST /exercises/definitions/{id}/media/image`
- **THEN** сервис отклоняет запрос со статусом `400 Bad Request` и не изменяет сохранённые файлы и поля записи

### Requirement: Сидинг медиафайлов и атрибуции из датасета

При сидинге из артефакта `exercises-dataset` система SHALL копировать `.jpg` и `.gif` в `EXERCISES_MEDIA_DIR/{id}/`, записывать `image_url`, `gif_url`, `media_id` и `attribution`. Для `core`-упражнений сидер MUST заполнять только отсутствующие медиа без перезаписи кастомных файлов, а runtime `exercises-service` MUST работать без исходного репозитория датасета.

#### Scenario: Сидинг нового упражнения с превью, GIF и атрибуцией

- **WHEN** сидер импортирует новое упражнение из валидированного артефакта `exercises-dataset`
- **THEN** файлы `image.jpg` и `animation.gif` размещаются в `EXERCISES_MEDIA_DIR/{id}/`, а запись в `exercise_list` получает `image_url`, `gif_url`, `media_id` и `attribution = "© Gym visual — https://gymvisual.com/"`

#### Scenario: Защита кастомных медиа существующего core-упражнения

- **WHEN** у `core`-упражнения уже задан `gif_url` и на диске есть его файл, и запускается сидер с сопоставленной записью из датасета
- **THEN** существующий `gif_url` и файл `animation.gif` не перезаписываются, а отсутствующее превью (`image_url` = `NULL`) заполняется из датасета
