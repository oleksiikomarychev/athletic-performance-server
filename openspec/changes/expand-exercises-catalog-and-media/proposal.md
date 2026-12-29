# Proposal

## Why

Текущий каталог упражнений (`exercise_list` в `exercises-service`) насчитывает ~157 реальных записей без локализованных названий/инструкций и без наполненного набора превью и GIF-анимаций, что ограничивает разнообразие тренировочных планов и пользовательского поиска. Расширение каталога за счёт полного датасета `hasaneyldrm/exercises-dataset` (`origin/main`, 1 324 записей с `images/*.jpg` и `videos/*.gif`) невозможно выполнить «наивным импортом»: у датасета несовместимая таксономия мышц и оборудования, отсутствуют `uk`-переводы, а ряд внутренних потребителей (`user-max-service`, `plans-service`, `agent-service`, `gateway`) имеет скрытые ограничения на `limit=50`, баги кеширования/фильтрации и потерю полей в gRPC-прокси, которые приведут к деградации на ~1 400+ упражнениях.

## What Changes

### Согласованный объём (backend `WorkoutApp`)

- **Эволюция схемы `exercise_list` (обратно совместимо):**
  - Сохранить без изменений все существующие ID (`1..177`, включая 60 `exercise_definition_id` из `services/calendar_plans.json`), канонические `name` (EN), 55 ключей `muscle_metadata.json`, 5 канонических значений `equipment` (`barbell`, `dumbbells`, `machine`, `cable`, `bodyweight`), `movement_type`, `region`, `root_exercise_id`.
  - Вернуть колонку `image_url` в SQLAlchemy-модель и БД (ранее удалённую миграцией `8dcae771c7a8`, но сохранившуюся в Pydantic/клиенте).
  - Добавить колонки: `external_source`, `external_id` (с частичным `UNIQUE (external_source, external_id)`), `media_id`, `attribution`, `equipment_detail` (28 детальных снарядов датасета), `catalog_tier` (`core` | `extended` | `custom`), `name_i18n` (`{"en": ..., "uk": ...}`), `aliases` (`list[str]`), `instructions` (`{"en": ..., "uk": ...}`), `instruction_steps` (`{"en": [...], "uk": [...]}`), `search_text` с индексом `GIN (gin_trgm_ops)`.
  - Добавить новую группу `Cardio` в `muscle_group` (29 кардио-упражнений датасета с пустым `target_muscles: []`), сохранив все 16 существующих групп `muscle_metadata.json`.
- **Офлайн-пайплайн обогащения (LLM + валидация) и идемпотентный сидер:**
  - Детерминированная дедупликация 8 внутренних дублей датасета, очистка `(male)`/`(female)` и матчинг с существующими ~157 `core`-упражнениями.
  - Офлайн LLM-обогащение батчами с checkpoint/resume: разметка `target_muscles`/`synergist_muscles` (строго из 55 ключей), `movement_type`, `region`, `root_exercise_id`, а также полный перевод на `en` и `uk` (`name_i18n`, `instructions`, `instruction_steps`) как для новых ~1 200 записей, так и для существующих `core`-упражнений.
  - Zero-trust валидатор и версионируемый JSON-артефакт + идемпотентный сидер: для существующих `core` ID дописываются **только** новые поля (без перезаписи проверенной метадаты и без потери ссылок `calendar_plans.json`); для новых записей выполняется идемпотентный upsert по `(external_source, external_id)` с копированием `.jpg` и `.gif` в `EXERCISES_MEDIA_DIR/{id}/`.
- **Раздача и загрузка медиа (`images/*.jpg` + `videos/*.gif`) в `exercises-service`:**
  - Добавить отсутствующий `GET /exercises/definitions/{id}/media/image` (с поддержкой `image/jpeg`, `image/png`, `image/webp`, `Cache-Control`, `ETag` и `404` при отсутствии файла).
  - Исправить `POST /exercises/definitions/{id}/media/image` (валидация растровых изображений вместо GIF-only) и убрать взаимное затирание `image_url`/`gif_url` при раздельной загрузке.
  - Поддерживать поле `attribution` (`© Gym visual — https://gymvisual.com/`) на записях с медиа из датасета.
- **API, поиск, компактная проекция и кеш в `exercises-service`:**
  - В `GET /exercises/definitions/` по умолчанию **не передавать** тяжёлые `instructions` и `instruction_steps` (передавать их в `GET /exercises/definitions/{id}` и опционально в списке при `?include_instructions=true`).
  - Починить баг Redis smart-cache (сейчас `search` не включён в ключ кеша `get_smart_exercise_list`).
  - Добавить поиск по `search_text` (`en` + `uk` + `aliases`) с приоритизацией `core` и `similarity()`, а также фильтрацию по `catalog_tier`, `movement_type`, `region`, `equipment_detail` и поддержку повторяющихся query-параметров (`equipment=a&equipment=b`).
- **Перевод `gateway` на HTTP-прокси + общий `httpx.AsyncClient`:**
  - Перевести `GET /api/v1/exercises/definitions/{exercise_id}` и `GET /api/v1/exercises/definitions/?ids=...` в `gateway` с gRPC на HTTP-прокси к `exercises-service` для устранения потери метадаты (`target_muscles`, `synergist_muscles`, `movement_type`, `region`, `root_exercise_id`, `name_i18n`, `instructions`, `attribution`).
  - Ввести переиспользуемый `httpx.AsyncClient` с connection pooling (keep-alive) в `gateway` (инициализация/закрытие в lifespan) вместо создания нового клиента на каждый вызов `_proxy_request`.
  - Сохранить существующий gRPC-сервер `ExercisesService` обратно совместимым (без удаления RPC-методов).
- **Рефакторинг внутренних потребителей под каталог 1 400+:**
  - `user-max-service`: снять обрезку `get_all_exercises_meta()` на 50 записях (полная компактная вычитка каталога).
  - `plans-service` (`macro_engine`): заменить многостраничный цикл по `limit=50` на серверный фильтр в `exercises-service` (1–2 запроса вместо ~30).
  - `agent-service`: ограничить дефолтный промпт `mass_edit` и `plan_generation` слоем `catalog_tier=core` + серверным поиском, починить баг ключа `_EXERCISES_CACHE` (по `available_equipment`) и мультипараметров `equipment`/`search`, перевести `plan_analysis` на выборку строго по `ids=...` плана.
- **Совместимость ClickHouse CDC (`analytics/`):**
  - Обновить `raw.exercise_list*` и `analytics.dim_exercises` под новые аналитические колонки (`external_source`, `external_id`, `equipment_detail`, `catalog_tier`) и включить `input_format_skip_unknown_fields = 1` в Kafka-таблице для безопасной эволюции схемы.

### Non-goals (вне рамок этого change)

- Изменения во Flutter-клиенте (`workoutapp_clients/flutter_app` — отображение `name_i18n`/`instructions`/`attribution`, перевод `ExerciseSelectionScreen` на серверный поиск): выносятся в отдельный клиентский change после стабилизации backend-контракта.
- Перенос хранения медиа из `EXERCISES_MEDIA_DIR` в RustFS/S3 (абстракция `MediaStorage` готовит точку расширения, но миграция бакета не входит в этот change).
- Изменение формул расчёта 1RM, RPE, `EXERCISE_EQUIPMENT_SCALE` и структуры `services/calendar_plans.json`.
- Удаление существующих тестовых/E2E строк в `exercise_list` (`id 75, 78, 85..89`) — допускается только мягкое скрытие через `catalog_tier` без удаления строк и FK.

### Предложения и открытые продуктовые вопросы (не зафиксированы как SHALL)

- **Политика `ACCESS` на мутации каталога:** сейчас `POST/PUT/DELETE /api/v1/exercises/definitions/*` и `POST /batch-upsert` в `gateway` проксируются с обычной пользовательской авторизацией. В рамках этого change предлагается либо явно ограничить `batch-upsert`/системные мутации внутренним секретом/админской ролью, либо зафиксировать сохранение текущей политики как отдельное решение владельца (до согласования не оформляется как жёсткий пересмотр ролевой модели).
- **Коммерческое лицензирование медиа Gym visual:** согласно `NOTICE.md` исходного репозитория, клонирование репо не даёт самостоятельной коммерческой лицензии на 180×180 GIF/JPG Gym visual; проверка/приобретение лицензии перед релизом в App Store / Google Play остаётся организационной задачей владельца продукта.

## Capabilities

### New Capabilities
- `exercise-catalog`: канонический расширенный каталог упражнений (`exercise_list`), инварианты сохранности `core`-записей и таксономии (`muscle_metadata.json`, 5 канонических `equipment`, `calendar_plans.json`), локализация `en`/`uk` (`name_i18n`, `instructions`, `instruction_steps`, `aliases`), компактная проекция списка vs полная карточка, многоязычный поиск/фильтрация, идемпотентный сидинг из валидированного офлайн-артефакта, совместимость `gateway` (HTTP-прокси + pooled `httpx.AsyncClient`), внутренних потребителей (`user-max-service`, `plans-service`, `agent-service`) и ClickHouse CDC.
- `exercise-media-serving`: хранение, загрузка и раздача превью-изображений (`image_url`, `GET/POST /exercises/definitions/{id}/media/image`) и GIF-анимаций (`gif_url`, `GET/POST /exercises/definitions/{id}/media/gif`) без взаимного затирания, с валидацией форматов, поддержкой `attribution` и заголовками, совместимыми с edge-кешированием Nginx (`edge-media-delivery`).

### Modified Capabilities
<!-- Существующие capabilities (`edge-media-delivery`, `edge-reverse-proxy`, `plan-application`) не меняют свои требования; `exercise-media-serving` приводит `exercises-service` в полное соответствие с уже действующим `edge-media-delivery`. -->

## Impact

### Область влияния по карте возможностей (`docs/architecture/system-map.md`)

| Поле | Детали |
| --- | --- |
| **Намерение** | Расширить каталог упражнений с ~157 до ~1 400+ записей (EN+UK + превью/GIF) без поломки существующих ID, таксономии, 44 календарных планов и внутренних потребителей. |
| **Возможности** | `EXERCISES` (основная), косвенные границы: `CALCULATIONS` (`user-max-service`), `PLAN` (`plans-service` `macro_engine`), `WORKOUT` (`workouts-service` аналитика), `AI` (`agent-service`), `EDGE` (`gateway`, `nginx` `edge-media-delivery`), `ANALYTICS` (Debezium -> ClickHouse). |
| **Границы (Producer → Consumer)** | `exercises-dataset` (offline) → `scripts/` (LLM enrichment + validator + seeder) → Postgres `exercise_list` + `EXERCISES_MEDIA_DIR` → `exercises-service` (HTTP + Redis) → `gateway` (shared `httpx.AsyncClient`) / `user-max-service` / `plans-service` / `agent-service` / `workouts-service` / Debezium → ClickHouse `raw.exercise_list` → `analytics.dim_exercises`. Соседний репозиторий `workoutapp_clients` не изменяется, сохраняется полная обратная совместимость его HTTP-контракта. |
| **Семейства контрактов** | **DATA** (применимо: `DEC-20261112-data-semantics-contract.md` — 55 ключей мышц, 5 канонических `equipment`, `en`/`uk` JSONB, неизменность `core` ID); **COMPAT** (применимо: `DEC-20261112-contract-compatibility.md` — обратная совместимость Flutter, переход `gateway` с gRPC на HTTP без потери полей, ClickHouse CDC); **READY** (применимо: `DEC-20261112-capability-readiness-contract.md` — работа без `exercises-dataset` в runtime, деградация Redis/отсутствующих медиа); **EVENT** (применимо: `DEC-20261112-event-delivery-contract.md` — Debezium CDC в ClickHouse `raw.exercise_list`); **EXEC** (применимо: `DEC-20261112-operation-execution-contract.md` — идемпотентность сидинга и `batch-upsert`, частичный сбой копирования медиа); **ACCESS** (применимо в части сохранения границ: `DEC-20261112-access-contract.md` — публичные `GET /media/{image,gif}`, аутентификация на мутациях; пересмотр ролевой модели мутаций каталога отмечен как открытый вопрос). |
| **Связанные решения и edge cases** | Принятые решения: [DEC-20261112-data-semantics-contract.md](../../docs/decisions/DEC-20261112-data-semantics-contract.md), [DEC-20261112-contract-compatibility.md](../../docs/decisions/DEC-20261112-contract-compatibility.md), [DEC-20261112-capability-readiness-contract.md](../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [DEC-20261112-event-delivery-contract.md](../../docs/decisions/DEC-20261112-event-delivery-contract.md), [DEC-20261112-operation-execution-contract.md](../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DEC-20261112-access-contract.md](../../docs/decisions/DEC-20261112-access-contract.md), [DEC-20261112-postgresql-without-sqlite-fallback.md](../../docs/decisions/DEC-20261112-postgresql-without-sqlite-fallback.md), [DEC-20261213-client-surfaces-and-l10n-scope.md](../../docs/decisions/DEC-20261213-client-surfaces-and-l10n-scope.md). Специфических edge cases по каталогу упражнений в `docs/edge-cases/` на момент создания change не обнаружено. |
| **Затронутые сервисы и файлы** | `services/exercises-service/` (models, schemas, alembic, repository, service, redis_client, routers, tests), `gateway/gateway_app/` (`main.py`, `routes/exercises.py`), `services/user-max-service/user_max_service/services/exercise_service.py`, `services/plans-service/plans_service/services/macro_engine.py`, `services/agent-service/agent_service/services/` (`mass_edit.py`, `plan_generation.py`, `plan_analysis.py`, `entity_resolver.py`), `analytics/clickhouse/init/` (`05_raw_exercises.sql`, `10_analytics_views.sql`, `11_refresh_views.sql`), `scripts/` (офлайн-обогащение, валидатор, сидер, `test_exercises_contracts.py`, `check_changed.py`). |
| **Выпуск и миграция** | Обратно совместимый выпуск без одновременного обновления Flutter: (1) обновить ClickHouse DDL / `input_format_skip_unknown_fields`, (2) выкатить Alembic-миграцию `exercises-service` (только nullable/default колонки + индексы), (3) выкатить обновлённые `exercises-service`, `gateway`, `user-max-service`, `plans-service`, `agent-service`, (4) запустить идемпотентный сидер каталога и медиа-файлов + инвалидацию Redis. Откат кода безопасен; откат добавленных `extended`-строк возможен только до появления ссылок на них в `exercise_instances`/`user_maxes`. |
