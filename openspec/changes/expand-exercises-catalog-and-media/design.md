# Design

## Context

Мотивация и согласованный объём описаны в [proposal.md](proposal.md), наблюдаемые контракты — в [specs/exercise-catalog/spec.md](specs/exercise-catalog/spec.md) и [specs/exercise-media-serving/spec.md](specs/exercise-media-serving/spec.md).

Текущие технические ограничения, определяющие дизайн:
- `exercise_list` в `services/exercises-service` (Alembic head `8dcae771c7a8`) не содержит колонки `image_url`, i18n-полей, внешнего идентификатора и атрибуции; при этом `id` (`1..177`, включая 60 ID в `services/calendar_plans.json`) являются внешними ключами (логическими) для `plans-service`, `workouts-service`, `user-max-service` и ClickHouse `analytics.fact_*`.
- Внешний датасет `hasaneyldrm/exercises-dataset` (`origin/main` `7455efa`, 1 324 записей) содержит `images/*.jpg` (180×180, ~10 МБ суммарно), `videos/*.gif` (180×180, ~130–200 МБ суммарно), `attribution` (`© Gym visual — https://gymvisual.com/`), но не содержит украинского (`uk`) и использует иную таксономию мышц/оборудования; локальный клон `exercise_repo/exercises-dataset` устарел на коммите `225b17d` без медиа.
- В `docker-compose.prod.yml` отсутствует `rustfs`, но у `exercises-service` примонтирован постоянный volume `exercises_data:/app/data` (`EXERCISES_MEDIA_DIR=/app/data/exercise_media`), а `nginx/templates/default.conf.template` (`edge-media-delivery`) и `gateway/gateway_app/main.py` уже настроены на публичную кешируемую раздачу `/api/v1/exercises/definitions/{id}/media/{image,gif}`.
- `gateway/gateway_app/routes/exercises.py` использует gRPC `ExercisesService` для `GET /{id}` и `GET /?ids=...` (теряя `target_muscles`, `synergist_muscles`, `movement_type`, `region`, `root_exercise_id`), а `_proxy_request` в `gateway/gateway_app/main.py` создаёт новый `httpx.AsyncClient` на каждый запрос.
- Потребители `user-max-service`, `plans-service` (`macro_engine`) и `agent-service` опираются на `GET /exercises/definitions/` (дефолт `limit=50`) и страдают от усечения каталога, 30-кратной пагинации, взрыва контекста LLM и бага кеширования `search` в `exercises-service`.

## Goals / Non-Goals

**Goals:**
- Обеспечить обратно совместимую эволюцию `exercise_list` и HTTP API без изменения существующих `core` ID, `calendar_plans.json` и расчётной математики.
- Построить детерминированный, проверяемый и воспроизводимый офлайн-пайплайн: дедупликация -> LLM-обогащение (`en` + `uk` + 55 мышц + `movement_type`/`region`/`root_exercise_id`) -> zero-trust валидатор -> идемпотентный сидер БД и медиа.
- Реализовать полноценную независимую раздачу и загрузку `image` и `gif` через `exercises-service` за абстракцией `MediaStorage`, совместимой с Nginx `media_cache` и текущим Flutter-клиентом.
- Перевести `gateway` `GET /definitions/{id}` и `?ids=...` на HTTP-прокси через единый переиспользуемый `httpx.AsyncClient` с keep-alive connection pool.
- Устранить узкие места масштабирования на ~1 400+ упражнениях в `exercises-service`, `user-max-service`, `plans-service`, `agent-service` и ClickHouse CDC.

**Non-Goals:**
- Изменение кода `workoutapp_clients/flutter_app` (запланировано отдельным клиентским change).
- Миграция медиа-архива в RustFS/S3 (абстракция `MediaStorage` подготавливает шов, но runtime-хранилищем остаётся `EXERCISES_MEDIA_DIR`).
- Изменение ролевой модели доступа на мутации каталога (`POST/PUT/DELETE /definitions`) без отдельного продуктового решения.
- Изменение формул `EXERCISE_EQUIPMENT_SCALE` / 1RM / RPE или пересчёт исторических тренировок.

## Decisions

### 1. Эволюция схемы `exercise_list` и двухуровневая таксономия

**Решение:** расширить таблицу `exercise_list` новой Alembic-миграцией (от `down_revision = "8dcae771c7a8"`), добавив только nullable/default-колонки и индексы:

```
exercise_list
  -- Существующие (без изменений контракта):
  id, name, muscle_group, equipment, target_muscles (JSON),
  synergist_muscles (JSON), movement_type, region, root_exercise_id, gif_url
  -- Возвращаемые / новые:
  image_url          VARCHAR(512) NULL
  external_source    VARCHAR(64)  NULL
  external_id        VARCHAR(64)  NULL
  media_id           VARCHAR(64)  NULL
  attribution        VARCHAR(255) NULL
  equipment_detail   VARCHAR(64)  NULL
  catalog_tier       VARCHAR(16)  NOT NULL DEFAULT 'extended'  -- 'core' | 'extended' | 'custom'
  name_i18n          JSONB        NULL  -- {"en": "...", "uk": "..."}
  aliases            JSONB        NULL  -- ["...", ...]
  instructions       JSONB        NULL  -- {"en": "...", "uk": "..."}
  instruction_steps  JSONB        NULL  -- {"en": [...], "uk": [...]}
  search_text        TEXT         NULL  -- конкатенация name + name_i18n.uk + aliases + equipment_detail
```

Индексы:
- Частичный уникальный индекс `uq_exercise_list_external_source_id ON exercise_list (external_source, external_id) WHERE external_source IS NOT NULL AND external_id IS NOT NULL`.
- `ix_exercise_list_search_text_gin` (`gin_trgm_ops` в Postgres; в SQLite-тестах не создаётся через dialect guard, сохраняя совместимость `test_exercises_contracts.py`, при этом прод/интеграционные проверки опираются на PostgreSQL согласно [DEC-20261112-postgresql-without-sqlite-fallback.md](../../docs/decisions/DEC-20261112-postgresql-without-sqlite-fallback.md)).
- B-tree индексы на `catalog_tier`, `equipment_detail`, `movement_type`, `region`.

**Почему не отдельная таблица `exercise_translations`:** в проекте зафиксировано ровно два языка (`en` и `uk`, [DEC-20261213-client-surfaces-and-l10n-scope.md](../../docs/decisions/DEC-20261213-client-surfaces-and-l10n-scope.md)), а `exercise_list` имеет ~1 400 строк. `JSONB` в одной таблице даёт zero-join чтение, простой CDC через Debezium (одна таблица -> один топик) и лёгкое расширение на новые локали в будущем.

**Маппинг `equipment` (5 канонических бакетов) vs `equipment_detail` (28 значений):**
- `barbell` <- `barbell`, `ez barbell`, `olympic barbell`, `trap bar`
- `dumbbells` <- `dumbbell`, `kettlebell`
- `machine` <- `leverage machine`, `smith machine`, `sled machine`, `assisted`, `elliptical machine`, `skierg machine`, `stationary bike`, `stepmill machine`, `upper body ergometer`
- `cable` <- `cable`, `band`, `resistance band`, `rope`
- `bodyweight` <- `body weight`, `weighted`, `stability ball`, `medicine ball`, `bosu ball`, `roller`, `wheel roller`, `tire`, `hammer`
- `equipment_detail` нормализуется в `snake_case` (`ez_barbell`, `body_weight`, `smith_machine`, `kettlebell`, ...).

**Маппинг `muscle_group`:** 18 из 19 пар `(category, target)` датасета маппятся в 16 существующих групп `muscle_metadata.json`; для `cardio | cardiovascular system` (29 записей) вводится `muscle_group = "Cardio"`, `target_muscles = []`, `region = None` (не ломает `Region` enum `upper`/`lower` и даёт нейтральный коэффициент `1.0` в `user-max-service`).

### 2. Офлайн-пайплайн обогащения (LLM + Zero-Trust Validator + Idempotent Seeder)

Вся LLM-логика и обращение к исходному репозиторию `exercises-dataset` изолированы в офлайн CLI-скриптах в `scripts/exercises_catalog/`:

```
1. prepare_dataset.py
   - Проверяет/принимает путь к exercises-dataset @ 7455efa и снапшот core ID 1..177
   - Дедуплицирует 8 внутренних дублей датасета (manifest дублей)
   - Чистит (male)/(female), приводит name к Title Case, исходное имя кладёт в aliases
   - Вычисляет кандидатов на совпадение с 157 core-упражнениями (exact + token/trigram)
   - Проставляет детерминированный базовый маппинг equipment / muscle_group

2. enrich_catalog_llm.py
   - Использует google-genai (уже в зависимостях проекта) со строгим JSON Schema output
   - Работает батчами по 20–30 записей с checkpoint/resume на диск (JSONL cache)
   - Для кандидатов core-merge: подтверждает/отклоняет эквивалентность с обоснованием
   - Для новых записей: размечает target_muscles/synergist_muscles (enum 55 ключей),
     movement_type, region, root_exercise_id (только валидные core ID или null),
     name_i18n (en/uk), instructions (en/uk), instruction_steps (en/uk)
   - Для существующих 157 core-упражнений: заполняет name_i18n (en/uk), instructions (en/uk),
     instruction_steps (en/uk), aliases (из сматченного датасета или генерация), не меняя
     канонических полей

3. validate_catalog_artifact.py (zero-trust)
   - Проверяет ВСЕ 60 ID из services/calendar_plans.json на наличие и неизменность
   - Проверяет неизменность id/name/muscle_group/equipment/target_muscles/synergist_muscles/
     movement_type/region/root_exercise_id для всех 157 core-записей
   - Проверяет принадлежность всех мышц 55 ключам muscle_metadata.json
   - Проверяет equipment ∈ {barbell, dumbbells, machine, cable, bodyweight}
   - Проверяет отсутствие циклов в root_exercise_id и валидность ссылок
   - Проверяет непустые en/uk в name_i18n, instructions, instruction_steps
   - Проверяет наличие физических .jpg и .gif файлов по media manifest
   - Выгружает человекочитаемый отчёт по спорным merge-решениям и падает при любом нарушении

4. seed_exercises_catalog.py (idempotent runtime/deploy job)
   - Поддерживает --dry-run, --db-url, --media-dir, --dataset-media-root
   - Политика атомарности: батчевый upsert БД выполняется в транзакции(ях) с сохранением
     порядка (сначала core backfill, затем extended upsert, затем root_exercise_id привязка,
     затем синхронизация pg_get_serial_sequence('exercise_list', 'id'))
   - Политика копирования медиа: атомарная запись через temp-файл + os.replace в
     {EXERCISES_MEDIA_DIR}/{id}/{image.jpg, animation.gif}; существующий кастомный файл
     core-упражнения не перезаписывается без --overwrite-media
   - По завершении инвалидирует кеш Redis exercises-service
```

**Отделение политики атомарности/повторов от механизма:**
- Политика сидинга — **идемпотентный upsert + безопасный повтор**: при сбое копирования отдельного медиафайла транзакция БД не фиксирует `image_url`/`gif_url` для нескопированного файла (либо копирование медиа идёт до фиксации URL в БД), повторный запуск дозаписывает недостающие файлы и строки без дублирования.
- Политика `batch-upsert` API — сохраняется транзакционная атомарность батча в БД с rollback при ошибке и последующей инвалидацией Redis.

### 3. Медиа-хранение и раздача (`MediaStorage` + `exercise_definition_router.py`)

- Ввести тонкую абстракцию `MediaStorage` (текущая реализация — `LocalFileMediaStorage` поверх `EXERCISES_MEDIA_DIR`), инкапсулирующую чтение/запись `{id}/image.{ext}` и `{id}/animation.gif`.
- Добавить `GET /exercises/definitions/{exercise_list_id}/media/image` (ищет `image.jpg`, `image.jpeg`, `image.png`, `image.webp` в каталоге упражнения), возвращая `FileResponse` с корректным `media_type`, `Cache-Control: public, max-age=86400` и `ETag`; аналогичные заголовки добавить в `GET /media/gif`.
- В `POST /media/image` заменить `_validate_gif_upload` на `_validate_image_upload` (сигнатуры JPEG `FF D8 FF`, PNG `89 50 4E 47`, WebP `RIFF....WEBP`, лимит 10 МБ), сохранять с соответствующим расширением (удаляя старые `image.*` других расширений) и обновлять **только** `image_url`, не трогая `gif_url`.
- В `POST /media/gif` обновлять **только** `gif_url`, не трогая `image_url`.
- **Альтернатива, от которой отказались:** раздача через RustFS `/media/` — в `docker-compose.prod.yml` RustFS не развёрнут, а существующий Flutter-клиент `_toAbsoluteUrl` преобразует относительный путь `/media/...` в `/api/v1/media/...`, что сломало бы совместимость. При использовании `/exercises/definitions/{id}/media/{image,gif}` работают и dev, и prod, и Nginx `edge-media-delivery`, и текущий Flutter, а `MediaStorage` позволит перенести бэкенд хранения на RustFS в будущем без смены URL.

### 4. API, компактная проекция, поиск и Redis-кеш в `exercises-service`

- **Компактная проекция:** `GET /exercises/definitions/` принимает `include_instructions: bool = False`. При `False` (дефолт) сериализуется облегчённая проекция (поля `instructions` и `instruction_steps` исключаются/возвращаются как `None` с исключением из payload или `exclude={"instructions", "instruction_steps"}` — в БД их можно даже не вычитывать через `defer()` для больших списков!). `GET /exercises/definitions/{id}` всегда возвращает полную модель с `instructions` и `instruction_steps`.
- **Фильтры и query-параметры:**
  - `muscle_group: list[str] | None`, `equipment: list[str] | None`, `equipment_detail: list[str] | None`, `movement_type: list[str] | None`, `region: list[str] | None`, `catalog_tier: list[str] | None` — принимать через FastAPI `Query(None)` с поддержкой **обоих** форматов (`?equipment=barbell,dumbbells` и `?equipment=barbell&equipment=dumbbells`).
  - `limit: int = Query(50, ge=1, le=2000)`, `offset: int = Query(0, ge=0)`.
- **Многоязычный поиск:** при заданном `search` использовать `search_text` (`pg_trgm` `%` + `ILIKE` для коротких запросов `< 3` символов в Postgres; `ILIKE` fallback для SQLite unit-тестов), сортировка: `CASE WHEN catalog_tier = 'core' THEN 0 ELSE 1 END`, затем `similarity(search_text, :q) DESC`, затем `id ASC`.
- **Исправление Redis-кеша:**
  - В `generate_filters_hash` включить **все** параметры фильтрации: `muscle_groups`, `equipment_types`, `equipment_details`, `movement_types`, `regions`, `catalog_tiers`, `include_instructions`, `limit`, `offset`, `search` (для произвольного `search` использовать отдельный префикс `exercises:search:` с коротким TTL 120s либо байпас smart-list кеша).
  - При `invalidate_exercise_cache()` сбрасывать не только `exercises:def:list:all`, но и версионный токен каталога (`exercises:catalog:version` INCR), который входит в ключ всех списков/фильтров — это гарантирует мгновенную инвалидацию **всех** фильтрованных страниц без `KEYS *` / `SCAN`!

### 5. Перевод `gateway` на HTTP-прокси + общий `httpx.AsyncClient`

- В `gateway/gateway_app/main.py` создать и хранить в lifespan приложения единый `httpx.AsyncClient` (с `httpx.Limits(max_connections=100, max_keepalive_connections=30, keepalive_expiry=30.0)`, `http2=False` для uvicorn HTTP/1.1 keep-alive и закрытием в `finally` lifespan). При вызове `_proxy_request` вне lifespan (например, в unit-тестах) безопасно использовать ленивую инициализацию/fallback.
- В `gateway/gateway_app/routes/exercises.py`:
  - `GET /api/v1/exercises/definitions/{exercise_id}` проксирует HTTP в `{EXERCISES_SERVICE_URL}/exercises/definitions/{exercise_id}`.
  - `GET /api/v1/exercises/definitions/` (как с `ids=...`, так и без `ids`) проксирует HTTP в `{EXERCISES_SERVICE_URL}/exercises/definitions/`.
  - Явно зарегистрировать (или подтвердить тестом) проксирование `GET /api/v1/exercises/definitions/{exercise_id}/media/{image,gif}` через общий `httpx.AsyncClient` с сохранением `Content-Type`, `Cache-Control`, `ETag` и статуса `404`.
- **Альтернатива, от которой отказались:** расширение `proto/exercises.proto` и перегенерация `proto_gen` в 6 сервисах. Проверка кода показала, что `ExercisesService` gRPC вызывает только `gateway`, а HTTP keep-alive passthrough устраняет двойную сериализацию (`Pydantic -> Proto -> dict -> JSON`) и полностью ликвидирует дрейф схем. Существующий `grpc_server.py` сохраняется без удаления RPC (обратная совместимость).

### 6. Рефакторинг внутренних потребителей

- **`user-max-service` (`services/user-max-service/user_max_service/services/exercise_service.py`):** перевести `get_all_exercises_meta` / `get_all_exercises_meta_async` на постраничную вычитку (`limit=500`, `include_instructions=false` до пустой/неполной страницы) с тем же TTL-кешем в памяти.
- **`plans-service` (`services/plans-service/plans_service/services/macro_engine.py`):** в `_ids()` передавать поддерживаемые поля `selector` (`movement_type`, `region`, `muscle_group`, `equipment`) напрямую в query `GET /exercises/definitions/?limit=500&...`, сокращая ~30 последовательных запросов до 1–2.
- **`agent-service`:**
  - `mass_edit.py` (`fetch_exercise_definitions`): запрашивать `catalog_tier=core&limit=500` (компактный формат `- Name [UK] (ID: N, group, equip)`) и дополнять кандидатами из поиска по упоминаниям из `prompt`, вместо дампа всех 1 400 записей.
  - `plan_generation.py`: передавать `catalog_tier=core&limit=500` + comma-separated `equipment=...`, а `_EXERCISES_CACHE` индексировать по `tuple(sorted(equipment))` (устранение отравления кеша между пользователями с разным оборудованием).
  - `plan_analysis.py` (`fetch_exercise_definitions_map`): запрашивать определения строго по `ids=...` упражнений, реально присутствующих в анализируемом плане (с разбивкой на батчи по 200 ID).
  - `entity_resolver.py` (`_fetch_exercise_definitions_by_names`): делать параллельные/последовательные запросы `search=<single_name>&limit=10` (вместо нерабочего `search=a&search=b`), а fallback ограничить `catalog_tier=core&limit=500`.

### 7. Применимость 6 семейств контрактов (`docs/decisions/DEC-20261112-*`)

- **DATA (`DEC-20261112-data-semantics-contract.md`):**
  - Смысл и допустимость: `target_muscles`/`synergist_muscles` — строго ключи `muscle_metadata.json` (55); `equipment` — строго 5 канонических бакетов; `equipment_detail` — уточняющий тег снаряда; `name` — канонический EN; `name_i18n`/`instructions`/`instruction_steps` — словари `{"en": ..., "uk": ...}`; `Cardio` имеет `target_muscles = []`, `region = None`.
  - Влияние правки исходника на зависимые данные: `core` ID (`1..177`) не меняют канонические поля, поэтому исторические `exercise_instances`, `user_maxes`, аналитика мышечного объёма и 44 плана `calendar_plans.json` не пересчитываются и не деградируют.
- **COMPAT (`DEC-20261112-contract-compatibility.md`):**
  - Потребители: `workoutapp_clients` (Flutter — без изменений в этом change), `gateway`, `plans-service`, `workouts-service`, `user-max-service`, `agent-service`, ClickHouse CDC.
  - Изменения схемы строго аддитивные (nullable/default колонки, новые опциональные поля JSON, дефолт списка без `instructions` совместим со старым Flutter, который не читал `instructions`).
  - Порядок выпуска: ClickHouse DDL -> Alembic-миграция -> деплой сервисов (`exercises-service`, `gateway`, `user-max-service`, `plans-service`, `agent-service`) -> запуск сидера + инвалидация Redis.
- **READY (`DEC-20261112-capability-readiness-contract.md`):**
  - Зависимости `exercises-service`: PostgreSQL (обязательна для операций каталога), Redis (опциональна — при отказе деградирует в БД), `EXERCISES_MEDIA_DIR` (опциональна для JSON-каталога; отсутствие конкретного файла даёт `404` только на `/media/{image,gif}`, не ломая каталог). Репозиторий `exercises-dataset` НЕ является runtime-зависимостью.
- **EVENT (`DEC-20261112-event-delivery-contract.md`):**
  - Идентичность и порядок: Debezium `pgoutput` публикует события по PK `id` в `exercises-db.public.exercise_list`; `raw.exercise_list` (`ReplacingMergeTree(_version)`) и `analytics.dim_exercises` дедуплицируют повторные/обновлённые события по `__source_ts_ms`.
  - Эволюция схемы: `analytics/clickhouse/init/05_raw_exercises.sql` (`raw.exercise_list_kafka`) дополняется `input_format_skip_unknown_fields = 1` + аналитическими колонками `external_source`, `external_id`, `equipment_detail`, `catalog_tier`, а `10_analytics_views.sql` / `11_refresh_views.sql` пробрасывают их в `analytics.dim_exercises`. Отставание проекции не блокирует операционный каталог; при отставании или replay `ReplacingMergeTree` сходится к последней версии по `_version`.
- **ACCESS (`DEC-20261112-access-contract.md`):**
  - Чтение `/api/v1/exercises/definitions/{id}/media/{image,gif}` остаётся публичным (`edge-media-delivery`), JSON-чтение каталога через `gateway` требует аутентификации пользователя или `X-Internal-Secret`, путь через Redis-кеш/AI (`agent-service`) не расширяет права (каталог упражнений — общий справочник без персональных данных).
  - Предложение об ограничении `POST/PUT/DELETE /definitions` и `POST /batch-upsert` только внутренней/админской границей вынесено как открытый вопрос в `proposal.md` и не объявлено принятым решением.
- **EXEC (`DEC-20261112-operation-execution-contract.md`):**
  - Сидер каталога идемпотентен, поддерживает `--dry-run`, проверяет валидацию до записи и при частичном сбое копирования медиа не публикует битые `image_url`/`gif_url`.

## Risks / Trade-offs

- **[Качество LLM-разметки мышц и переводов `uk` на ~1 300 упражнениях]** -> Офлайн zero-trust валидатор (строгий enum 55 мышц, 5 `equipment`, отсутствие циклов `root_exercise_id`), выборочная ручная проверка отчёта по merge-кандидатам и спорным `compound/isolation`, версионирование JSON-артефакта в Git для точечных правок без перезапуска LLM.
- **[Права на медиа Gym visual (`NOTICE.md`)]** -> Храним и отдаём поле `attribution` (`© Gym visual — https://gymvisual.com/`) в соответствии с `NOTICE.md`; за фасадом `/media/{image,gif}` + `MediaStorage` можно заменить медиапакет на собственные ассеты в любой момент без изменения API и клиентских URL.
- **[Объём ~150–200 МБ медиа в Docker volume `exercises_data`]** -> Не коммитить бинарные GIF/JPG в Git `WorkoutApp`; сидер копирует файлы из локального/CI клона `exercises-dataset` в `EXERCISES_MEDIA_DIR`, а Nginx `media_cache` снимает повторную нагрузку с `exercises-service`.
- **[Откат миграции после появления пользовательских ссылок на `extended` ID]** -> Откат кода и Alembic-колонок безопасен, но удаление новых строк `exercise_list` безопасно только пока на них нет ссылок в `exercise_instances`/`user_maxes`; в проде вместо удаления использовать мягкое скрытие.
- **[Shared `httpx.AsyncClient` в `gateway` при перезапуске upstream-контейнеров]** -> Ограничить `keepalive_expiry=30.0` и `max_keepalive_connections`, чтобы stale-соединения не залипали после редеплоя сервисов, и корректно закрывать клиент при остановке `gateway`.

## Migration Plan

1. **Подготовка артефакта (offline):** обновить `exercise_repo/exercises-dataset` до `7455efa`, запустить `prepare_dataset.py` -> `enrich_catalog_llm.py` -> `validate_catalog_artifact.py`, проверить отчёт по merge-кандидатам с `core` ID `1..177`, закоммитить валидированный JSON-артефакт и манифест дублей.
2. **ClickHouse CDC:** применить обновления `05_raw_exercises.sql`, `10_analytics_views.sql`, `11_refresh_views.sql` (`ALTER TABLE` / пересоздание Kafka-таблицы с `input_format_skip_unknown_fields = 1`) до добавления новых колонок в Postgres.
3. **База данных `exercises-service`:** выполнить `alembic upgrade head` (аддитивная миграция, без блокирующей перезаписи таблицы).
4. **Деплой сервисов:** обновить `exercises-service`, `gateway`, `user-max-service`, `plans-service`, `agent-service`. Старый Flutter продолжает работать без изменений.
5. **Сидинг и прогрев:** запустить `seed_exercises_catalog.py --dry-run`, затем боевой прогон с копированием медиа в `EXERCISES_MEDIA_DIR` и инвалидацией Redis-кеша. Проверить выборки `core` ID (`calendar_plans.json`), `GET /media/image`, `GET /media/gif` и ClickHouse `analytics.dim_exercises`.
6. **Откат:** откат образов сервисов безопасен благодаря аддитивности новых колонок; при необходимости отката схемы (`alembic downgrade 8dcae771c7a8`) сначала убедиться в отсутствии внешних зависимостей на новые поля.

## Open Questions

- **Ограничение доступа (`ACCESS`) к мутациям каталога (`POST/PUT/DELETE /definitions`, `POST /batch-upsert`):** нужно ли закрывать их админским клеймом / `X-Internal-Secret` в отдельном security-change или в рамках этого change после подтверждения владельцем (не меняет выбранную архитектуру каталога и медиа).
- **Модель LLM для офлайн-прогона:** выбор конкретной модели Gemini (`gemini-2.5-pro` vs `gemini-2.5-flash`) настраивается флагом CLI `--model` в `enrich_catalog_llm.py` и не влияет на спецификации.
