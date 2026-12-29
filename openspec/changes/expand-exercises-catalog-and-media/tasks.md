# Tasks

## 1. Схема БД, модели и миграция (`exercises-service`)

- [x] 1.1 Добавить в `services/exercises-service/exercises_service/models.py` колонки `image_url`, `external_source`, `external_id`, `media_id`, `attribution`, `equipment_detail`, `catalog_tier` (default `'extended'`), `name_i18n`, `aliases`, `instructions`, `instruction_steps`, `search_text` и индексы (частичный `UNIQUE (external_source, external_id)`, B-tree на `catalog_tier`/`equipment_detail`/`movement_type`/`region`, Postgres `GIN (search_text gin_trgm_ops)`).
- [x] 1.2 Создать Alembic-миграцию в `services/exercises-service/alembic/versions/` от `down_revision = "8dcae771c7a8"` (аддитивная, с backfill `catalog_tier = 'core'` и `search_text` для существующих строк и безопасным `downgrade`).
- [x] 1.3 Обновить `services/exercises-service/exercises_service/schemas.py`: добавить `CatalogTier` (`core`, `extended`, `custom`), `ExerciseListSummaryResponse` / опциональные `name_i18n`, `aliases`, `equipment_detail`, `catalog_tier`, `external_source`, `external_id`, `media_id`, `attribution`, `instructions`, `instruction_steps`, сохраняя `name`, `image_url`, `gif_url` и полную обратную совместимость `ExerciseListCreate` (дефолт `catalog_tier = "custom"` при пользовательском создании).
- [x] 1.4 Добавить helper пересчёта `search_text` (из `name`, `name_i18n.uk`, `aliases`, `equipment_detail`) и вызывать его в `ExerciseRepository` при create/update/batch-upsert.

## 2. Хранение и раздача медиа (`exercises-service`)

- [x] 2.1 Вынести работу с файлами медиа в абстракцию `MediaStorage` (`LocalFileMediaStorage` поверх `EXERCISES_MEDIA_DIR`) с атомарной записью (`temp` + `os.replace`) и поиском превью `image.{jpg,jpeg,png,webp}` и анимации `animation.gif`.
- [x] 2.2 Добавить `GET /exercises/definitions/{exercise_list_id}/media/image` в `services/exercises-service/exercises_service/routers/exercise_definition_router.py` с определением MIME (`image/jpeg`, `image/png`, `image/webp`), заголовками `Cache-Control: public, max-age=86400`, `ETag` и возвратом `404 Not Found` без кеширующих заголовков при отсутствии файла; добавить те же кеш-заголовки в `GET /media/gif`.
- [x] 2.3 Исправить `POST /exercises/definitions/{exercise_list_id}/media/image`: заменить `_validate_gif_upload` на валидацию `JPEG`/`PNG`/`WebP` по сигнатуре байтов и размеру (<= 10 МБ), очищать старые файлы `image.*` других расширений и **не обнулять** `gif_url`.
- [x] 2.4 Исправить `POST /exercises/definitions/{exercise_list_id}/media/gif`: сохранять существующее значение `image_url` при загрузке GIF (убрать взаимное затирание).

## 3. Компактная проекция, многоязычный поиск, фильтрация и Redis-кеш (`exercises-service`)

- [x] 3.1 Обновить `GET /exercises/definitions/` и `ExerciseRepository.list_exercise_definitions`:
  - добавить параметры `include_instructions: bool = False`, `equipment_detail`, `movement_type`, `region`, `catalog_tier`, увеличить верхнюю границу `limit` до `2000`;
  - поддержать оба формата списков в query (`?equipment=a,b` и `?equipment=a&equipment=b`);
  - при `include_instructions=False` (дефолт) не вычитывать (`defer`) и не возвращать тяжёлые `instructions` и `instruction_steps`; в `GET /exercises/definitions/{id}` всегда возвращать полную карточку.
- [x] 3.2 Реализовать многоязычный поиск по `search_text` (`en` + `uk` + `aliases`) с `pg_trgm` (`%` + `ILIKE` для коротких запросов) в PostgreSQL и `ILIKE`-fallback для SQLite-тестов, с ранжированием `catalog_tier = 'core'` первыми, затем по `similarity()` и `id`.
- [x] 3.3 Исправить `services/exercises-service/exercises_service/redis_client.py` и `exercise_definition_service.py`: включить `search`, `equipment_detail`, `movement_type`, `region`, `catalog_tier`, `include_instructions` и версионный счётчик каталога (`exercises:catalog:version`) в ключ кеша; перевести `invalidate_exercise_cache` на инкремент версии каталога + удаление ключей отдельных ID; убедиться в прозрачной деградации при недоступности Redis.

## 4. Перевод `gateway` на HTTP-прокси и общий `httpx.AsyncClient`

- [x] 4.1 Ввести единый переиспользуемый `httpx.AsyncClient` с `httpx.Limits` (keep-alive pool) в lifespan `gateway/gateway_app/main.py` (с безопасным закрытием на shutdown и ленивым fallback вне lifespan для тестов) и перевести `_proxy_request` на этот клиент.
- [x] 4.2 В `gateway/gateway_app/routes/exercises.py` перевести `GET /api/v1/exercises/definitions/{exercise_id}` и `GET /api/v1/exercises/definitions/?ids=...` с gRPC на HTTP-прокси в `exercises-service`, сохраняя все поля ответа, заголовки и статусы `400`/`404`.
- [x] 4.3 Проверить и покрыть тестом проксирование публичных медиа-маршрутов `GET /api/v1/exercises/definitions/{exercise_id}/media/{image,gif}` через `gateway` (без `Authorization`, с сохранением `Content-Type`, `Cache-Control`, `ETag` и `404`).

## 5. Рефакторинг внутренних потребителей под каталог 1 400+

- [x] 5.1 `user-max-service` (`services/user-max-service/user_max_service/services/exercise_service.py`): перевести `get_all_exercises_meta` и `get_all_exercises_meta_async` на полную компактную вычитку каталога (пагинация по `limit=500`, `include_instructions=false`), устранив усечение на 50 записях.
- [x] 5.2 `plans-service` (`services/plans-service/plans_service/services/macro_engine.py`): в `_ids()` передавать фильтры `selector` (`movement_type`, `region`, `muscle_group`, `equipment`) прямо в `exercises-service` с `limit=500`, сократив 30-кратную постраничную вычитку.
- [x] 5.3 `agent-service`:
  - в `mass_edit.py` (`fetch_exercise_definitions`) запрашивать `catalog_tier=core&limit=500` + довыборку кандидатов через `search` по запросу пользователя;
  - в `plan_generation.py` передавать `catalog_tier=core&limit=500` и корректные фильтры `equipment`, а `_EXERCISES_CACHE` кешировать с ключом `tuple(sorted(equipment))`;
  - в `plan_analysis.py` (`fetch_exercise_definitions_map`) запрашивать метадату строго по `ids=...` упражнений плана (батчами по 200);
  - в `entity_resolver.py` (`_fetch_exercise_definitions_by_names`) выполнять поиск по каждому имени корректно и ограничить fallback `catalog_tier=core&limit=500`.

## 6. Офлайн-пайплайн обогащения (LLM + валидатор) и идемпотентный сидер

- [x] 6.1 Реализовать `scripts/exercises_catalog/prepare_dataset.py`: чтение `exercises-dataset` (`7455efa`) и снапшота текущих `core` ID (`1..177`), схлопывание 8 внутренних дублей, чистка `(male)`/`(female)` + Title Case -> `aliases`, детерминированный маппинг `equipment` (5 бакетов + 28 `equipment_detail`) и `muscle_group` (16 групп + `Cardio`), поиск кандидатов на merge с `core`.
- [x] 6.2 Реализовать `scripts/exercises_catalog/enrich_catalog_llm.py`: батчевый вызов `google-genai` (structured JSON output, checkpoint/resume в JSONL) для подтверждения merge с `core`, разметки `target_muscles`/`synergist_muscles` (строго из 55 ключей `muscle_metadata.json`), `movement_type`, `region`, `root_exercise_id` и переводов `en` + `uk` (`name_i18n`, `instructions`, `instruction_steps`) для всех новых и 157 `core`-упражнений.
- [x] 6.3 Реализовать zero-trust валидатор `scripts/exercises_catalog/validate_catalog_artifact.py` (инварианты 60 ID `calendar_plans.json`, неизменность `core`-полей, 55 ключей мышц, 5 `equipment`, ацикличность `root_exercise_id`, полнота `en`/`uk`, наличие `.jpg` и `.gif`, отчёт по merge-кандидатам).
- [x] 6.4 Реализовать идемпотентный сидер `scripts/exercises_catalog/seed_exercises_catalog.py` (`--dry-run`, backfill только новых полей для `core`, upsert новых записей по `(external_source, external_id)`, атомарное копирование `.jpg` и `.gif` в `EXERCISES_MEDIA_DIR/{id}/` без перезаписи кастомных медиа `core`, синхронизация sequence `exercise_list_id_seq`, инвалидация Redis).
- [x] 6.5 Обновить локальный клон `exercise_repo/exercises-dataset` до `7455efa`, прогнать `prepare_dataset.py` -> `enrich_catalog_llm.py` -> `validate_catalog_artifact.py`, провести ревью merge-отчёта и сохранить валидированный версионируемый JSON-артефакт каталога (без бинарных GIF/JPG в Git).

## 7. Совместимость аналитики ClickHouse CDC (`analytics/`)

- [x] 7.1 Обновить `analytics/clickhouse/init/05_raw_exercises.sql`: добавить колонки `external_source`, `external_id`, `equipment_detail`, `catalog_tier` в `raw.exercise_list` и `raw.exercise_list_kafka` и установить `input_format_skip_unknown_fields = 1` в настройках Kafka-таблицы.
- [x] 7.2 Обновить `analytics/clickhouse/init/10_analytics_views.sql` и `analytics/clickhouse/init/11_refresh_views.sql` для проброса `external_source`, `external_id`, `equipment_detail`, `catalog_tier` в `analytics.dim_exercises`, а также подготовить миграционный SQL для существующих инстансов ClickHouse.

## 8. Тесты, регрессии и память проекта

- [x] 8.1 Расширить тесты `services/exercises-service/tests/test_exercises_service.py` (компактная/полная проекция, многоязычный поиск `en`/`uk`/`aliases`, изоляция кеша `search` + фильтры, деградация Redis, `GET/POST /media/image` и `/media/gif` без взаимного затирания, `400`/`404`, `Cache-Control`).
- [x] 8.2 Добавить unit/contract-тесты для:
  - `gateway` (`shared httpx.AsyncClient`, `GET /api/v1/exercises/definitions/{id}`, `?ids=...`, `/media/{image,gif}`, сохранение `404`);
  - `user-max-service` (анализ с `id > 50` на каталоге > 50 записей);
  - `plans-service` (`macro_engine` с серверными фильтрами);
  - `agent-service` (`mass_edit` core-scope, `plan_generation` изоляция кеша по `available_equipment`, `plan_analysis` выборка по `ids`, `entity_resolver` поиск по нескольким именам);
  - `scripts/exercises_catalog/` (валидатор падает на нарушениях инвариантов; сидер идемпотентен при двойном запуске на PostgreSQL и не трогает `core` ID из `calendar_plans.json` и кастомные медиа).
- [x] 8.3 Проверить и при необходимости обновить `scripts/test_exercises_contracts.py` и маппинг наборов в `scripts/check_changed.py` (с проверкой `python3 scripts/check_changed.py --worktree --list` и прогоном наборов).
- [x] 8.4 Обновить `docs/architecture/system-map.md` (строка `EXERCISES`) и зафиксировать обнаруженные edge cases / решения в `docs/edge-cases/` или `docs/decisions/` (если применимо) до архивирования change.

---

## Verification

Таблица доказательств заполняется во время реализации (`/opsx-apply`) согласно `docs/development/change-completion.md`.

| Требование | Сценарий | Проверка | Результат | Ограничения |
| --- | --- | --- | --- | --- |
| `exercise-catalog`: Сохранение канонических ID, таксономии и ссылок планов | Сохранность всех упражнений из календарных планов при сидинге | `validate_catalog_artifact.py` + двойной прогон `seed_exercises_catalog.py` на `enriched_catalog.json` (temp SQLite + media) | passed (2026-12-25) | `total=1381 (core=157, extended=1224)`, `calendar_plan_ids=63/63`, `jpg=1316`, `gif=1316`; живой PostgreSQL/Redis — при деплое |
| `exercise-catalog`: Сохранение канонических ID, таксономии и ссылок планов | Классификация кардио-упражнений в группе Cardio | `uv run --no-sync pytest scripts/tests/test_exercises_catalog_pipeline.py` | passed (2026-12-24) | Подтверждено `muscle_group="Cardio"`, `target_muscles=[]`, `region=None` |
| `exercise-catalog`: Двуязычные метаданные и инструкции каталога (EN и UK) | Полная двуязычная карточка упражнения | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`) | passed (2026-12-24) | Проверено на SQLite in-memory; прогон на PostgreSQL после сидера — в Wave 6/8 |
| `exercise-catalog`: Двуязычные метаданные и инструкции каталога (EN и UK) | Обратная совместимость при отсутствии переводов у пользовательской записи | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`) | passed (2026-12-24) | `catalog_tier = "custom"`, `instructions = null` подтверждены |
| `exercise-catalog`: Компактная проекция списка и полная карточка определения | Дефолтный список без тяжёлых инструкций | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`) | passed (2026-12-24) | Проверено `defer()` и отсутствие ключей `instructions`/`instruction_steps` в JSON |
| `exercise-catalog`: Компактная проекция списка и полная карточка определения | Явный запрос инструкций в списке или в карточке | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`) | passed (2026-12-24) | Проверено `GET /{id}` и `?include_instructions=true` |
| `exercise-catalog`: Многоязычный поиск, фильтрация и изоляция кеша | Поиск по украинскому названию и синониму без коллизии кеша | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`) | passed (2026-12-24) | Проверено `?search=жим` vs `?search=присід`, TTL 120s, bump версии кеша; реальный Postgres `pg_trgm` проверен на уровне SQL-компиляции |
| `exercise-catalog`: Многоязычный поиск, фильтрация и изоляция кеша | Фильтрация по нескольким значениям оборудования и уровню каталога | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`) | passed (2026-12-24) | Проверены оба формата (`a,b` и `a&b`), `catalog_tier`, `movement_type`, `limit=2000` |
| `exercise-catalog`: Многоязычный поиск, фильтрация и изоляция кеша | Деградация при отказе Redis | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`) | passed (2026-12-24) | Проверены сбои на чтении, записи и инвалидации Redis |
| `exercise-catalog`: Идемпотентный офлайн-импорт и zero-trust валидация | Блокировка импорта при невалидном артефакте | `uv run --no-sync pytest scripts/tests/test_exercises_catalog_pipeline.py` | passed (2026-12-24) | Все 9 классов нарушений (мышцы, equipment, core-мутация, calendar_plans ID, циклы, пустой uk, дубли, медиа) блокируются с non-zero exit |
| `exercise-catalog`: Идемпотентный офлайн-импорт и zero-trust валидация | Повторный запуск сидера без создания дублей | Двойной прогон `python -m scripts.exercises_catalog.seed_exercises_catalog` на `enriched_catalog.json` (temp SQLite) | passed (2026-12-25) | Run 1: `extended_inserted=1224, images_copied=1316, gifs_copied=1316`; Run 2: `extended_inserted=0, media_preserved=2632, media_missing=0`; прогон на живом PostgreSQL (`setval`) и Redis — при деплое |
| `exercise-catalog`: Единообразный HTTP-контракт gateway для определений упражнений | Получение полной карточки упражнения через gateway | `uv run --no-sync pytest gateway/tests/test_exercises_routing.py gateway/tests/test_perimeter_security.py` | passed (2026-12-24) | 38 passed (incl. reuse `AsyncClient`, HTTP-only, spoofed `X-User-Id` guard) |
| `exercise-catalog`: Единообразный HTTP-контракт gateway для определений упражнений | Сохранение статуса 404 для отсутствующего упражнения | `uv run --no-sync pytest gateway/tests/test_exercises_routing.py` | passed (2026-12-24) | Проверены статусы `404` и `400` |
| `exercise-catalog`: Масштабирование внутренних потребителей на каталог 1 400+ | Расчёт анализа 1RM для нового extended-упражнения с ID выше 50 | `uv run --no-sync pytest services/user-max-service/tests/test_exercise_catalog_scaling.py` | passed (2026-12-24) | 6 passed (sync/async пагинация >500, IDs 500/650 в `analysis_service`) |
| `exercise-catalog`: Масштабирование внутренних потребителей на каталог 1 400+ | Выбор целевых упражнений в macro_engine через серверные фильтры | `uv run --no-sync pytest services/plans-service/tests/test_macro_selector_filters.py services/plans-service/tests/test_macro_set_calculation.py` | passed (2026-12-24) | 35 passed (серверные фильтры + `limit=500` + регрессия расчётов) |
| `exercise-catalog`: Масштабирование внутренних потребителей на каталог 1 400+ | Изоляция кеша оборудования и компактный контекст в agent-service | `uv run --no-sync pytest services/agent-service/tests/test_exercise_catalog_consumers.py` | passed (2026-12-24) | 9 passed (`plan_generation` cache isolation, `mass_edit`, `plan_analysis`, `entity_resolver`) |
| `exercise-catalog`: Совместимость CDC-потока каталога с ClickHouse | Прохождение события вставки расширенного упражнения через CDC | `uv run --no-sync pytest scripts/tests/test_clickhouse_exercises_ddl.py` | passed (2026-12-24) | 4 passed (DDL/MV/refresh/migration и `input_format_skip_unknown_fields = 1`); живой ClickHouse runtime не запускался |
| `exercise-media-serving`: Раздача превью-изображения и GIF-анимации упражнения | Получение превью и GIF-анимации для упражнения с обоими медиа | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`, 4 media tests) | passed (2026-12-24) | JPEG/GIF: `200`, `Content-Type`, `Cache-Control`, `ETag`; gateway-прокси — `test_exercises_routing.py` |
| `exercise-media-serving`: Раздача превью-изображения и GIF-анимации упражнения | Отсутствующий медиафайл возвращает 404 | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`, 4 media tests) | passed (2026-12-24) | `404` без `Cache-Control` |
| `exercise-media-serving`: Независимая загрузка превью и GIF без взаимного затирания | Последовательная загрузка превью и GIF сохраняет оба URL | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`, 4 media tests) | passed (2026-12-24) | также PNG/WebP с очисткой устаревших `image.*` |
| `exercise-media-serving`: Независимая загрузка превью и GIF без взаимного затирания | Отклонение некорректного формата превью | `python3 scripts/test_exercises_contracts.py` (`test_exercises_service.py`, 4 media tests) | passed (2026-12-24) | `400` (формат/content-type), `413` (>10 МБ) |
| `exercise-media-serving`: Сидинг медиафайлов и атрибуции из датасета | Сидинг нового упражнения с превью, GIF и атрибуцией | `uv run --no-sync pytest scripts/tests/test_exercises_catalog_pipeline.py` | passed (2026-12-24) | Проверено копирование `.jpg`/`.gif`, `attribution` и защита от битых URL при частичном сбое |
| `exercise-media-serving`: Сидинг медиафайлов и атрибуции из датасета | Защита кастомных медиа существующего core-упражнения | `uv run --no-sync pytest scripts/tests/test_exercises_catalog_pipeline.py` | passed (2026-12-24) | Существующий `gif_url` + файл не перезаписываются, пустой `image_url` дозаполняется |
