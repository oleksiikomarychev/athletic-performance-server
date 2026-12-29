# Spec Delta

## Purpose

Определяет наблюдаемое поведение расширенного каталога упражнений (`exercise_list`), инварианты сохранности базовых ID и таксономии для тренировочных планов и расчётов, двуязычную локализацию (`en` и `uk`), поиск, компактную и полную проекции API, идемпотентный сидинг и совместимость внутренних потребителей и аналитики.

## ADDED Requirements

### Requirement: Сохранение канонических ID, таксономии и ссылок планов

Система SHALL сохранять существующие идентификаторы `core`-упражнений и их канонические поля (`name`, `muscle_group`, `equipment`, `target_muscles`, `synergist_muscles`, `movement_type`, `region`, `root_exercise_id`) неизменными при расширении каталога. Все ключи `target_muscles` и `synergist_muscles` MUST принадлежать справочнику `muscle_metadata.json`, а `equipment` MUST принимать только значения из `{barbell, dumbbells, machine, cable, bodyweight}`.

#### Scenario: Сохранность всех упражнений из календарных планов при сидинге

- **WHEN** выполняется импорт расширенного каталога поверх базы с существующими `core`-упражнениями
- **THEN** каждый `exercise_definition_id` из `calendar_plans.json` остаётся доступным под прежним `id`, сохраняет неизменные `name`, `muscle_group`, `equipment`, `target_muscles`, `synergist_muscles`, `movement_type`, `region` и `root_exercise_id`, а дописываются только новые поля (`name_i18n`, `instructions`, `instruction_steps`, `aliases`, `equipment_detail`, `external_source`, `external_id`, `attribution`, `catalog_tier`)

#### Scenario: Классификация кардио-упражнений в группе Cardio

- **WHEN** в каталог импортируется кардио-упражнение из датасета
- **THEN** оно получает `muscle_group = "Cardio"`, пустой список `target_muscles = []`, каноническое значение `equipment` из допустимых 5 бакетов и точное название снаряда в `equipment_detail`

### Requirement: Двуязычные метаданные и инструкции каталога (EN и UK)

Каждое упражнение расширенного и базового каталога SHALL хранить каноническое английское имя в `name`, переводы названия в `name_i18n` (`en`, `uk`), текстовые инструкции в `instructions` (`en`, `uk`) и пошаговые списки в `instruction_steps` (`en`, `uk`), а также `aliases`, `equipment_detail`, `catalog_tier` (`core`, `extended`, `custom`) и `attribution` при наличии внешнего медиаисточника.

#### Scenario: Полная двуязычная карточка упражнения

- **WHEN** клиент запрашивает `GET /exercises/definitions/{id}` для импортированного или обогащённого `core`-упражнения
- **THEN** ответ `200 OK` содержит непустые `name`, `name_i18n.en`, `name_i18n.uk`, `instructions.en`, `instructions.uk`, `instruction_steps.en`, `instruction_steps.uk`, `equipment`, `equipment_detail` и `catalog_tier`

#### Scenario: Обратная совместимость при отсутствии переводов у пользовательской записи

- **WHEN** пользователь создаёт новое упражнение через `POST /exercises/definitions/` без указания `name_i18n`, `instructions` и `equipment_detail`
- **THEN** запись создаётся со статусом `201 Created`, `catalog_tier = "custom"` и `null`-значениями необязательных новых полей без нарушения существующего формата ответа

### Requirement: Компактная проекция списка и полная карточка определения

Эндпоинт `GET /exercises/definitions/` SHALL по умолчанию не включать поля `instructions` и `instruction_steps` в элементы списка, возвращая облегчённый набор метаданных. Полные `instructions` и `instruction_steps` MUST возвращаться в `GET /exercises/definitions/{id}`, а также в `GET /exercises/definitions/` при явном параметре `include_instructions=true`.

#### Scenario: Дефолтный список без тяжёлых инструкций

- **WHEN** потребитель вызывает `GET /exercises/definitions/?limit=50&offset=0` без параметра `include_instructions`
- **THEN** ответ `200 OK` возвращает массив определений с полями `id`, `name`, `name_i18n`, `muscle_group`, `equipment`, `equipment_detail`, `target_muscles`, `synergist_muscles`, `movement_type`, `region`, `root_exercise_id`, `catalog_tier`, `image_url`, `gif_url`, `attribution` и без заполненных `instructions` и `instruction_steps`

#### Scenario: Явный запрос инструкций в списке или в карточке

- **WHEN** потребитель вызывает `GET /exercises/definitions/{id}` или `GET /exercises/definitions/?ids=15,35&include_instructions=true`
- **THEN** ответ `200 OK` включает поля `instructions` и `instruction_steps` для возвращённых записей

### Requirement: Многоязычный поиск, фильтрация и изоляция кеша

`GET /exercises/definitions/` SHALL поддерживать нечёткий поиск по `name`, `name_i18n.uk` и `aliases` с приоритетом `core` и фильтрацию по `muscle_group`, `equipment`, `equipment_detail`, `movement_type`, `region`, `catalog_tier` (через запятую и повторяющимися параметрами). Ключ кеша MUST включать все параметры запроса (включая `search`), а при отказе Redis чтение MUST идти из PostgreSQL.

#### Scenario: Поиск по украинскому названию и синониму без коллизии кеша

- **WHEN** клиент последовательно запрашивает `GET /exercises/definitions/?search=жим` и `GET /exercises/definitions/?search=присід` при включённом Redis-кеше
- **THEN** первый запрос возвращает упражнения, совпадающие по украинскому названию или `aliases` с «жим», а второй возвращает выборку по «присід» и никогда не получает кешированный результат первого запроса

#### Scenario: Фильтрация по нескольким значениям оборудования и уровню каталога

- **WHEN** потребитель запрашивает `GET /exercises/definitions/?equipment=barbell&equipment=dumbbells&catalog_tier=core&movement_type=compound`
- **THEN** ответ `200 OK` содержит только `core`-упражнения с `movement_type = "compound"` и `equipment` из `{barbell, dumbbells}`

#### Scenario: Деградация при отказе Redis

- **WHEN** Redis недоступен во время запроса `GET /exercises/definitions/?search=squat`
- **THEN** `exercises-service` выполняет запрос напрямую в PostgreSQL и возвращает корректный ответ `200 OK`

### Requirement: Идемпотентный офлайн-импорт и zero-trust валидация

Офлайн-валидатор SHALL проверять обогащённый артефакт каталога перед сидингом и MUST завершаться с ненулевым кодом при нарушении любого инварианта (неизвестные ключи мышц, недопустимый `equipment`, изменение `core`-полей, отсутствие ID из `calendar_plans.json`, циклы `root_exercise_id`, пустые `en`/`uk` переводы или отсутствующие медиафайлы). Сидер MUST быть идемпотентным при повторном запуске и не создавать дубликаты по `(external_source, external_id)`.

#### Scenario: Блокировка импорта при невалидном артефакте

- **WHEN** валидатор запускается на артефакте, содержащем неизвестный ключ мышцы или изменённый `muscle_group` существующего `core` ID
- **THEN** валидатор завершается с ошибкой, выводит конкретный список нарушений и не допускает запись в базу данных

#### Scenario: Повторный запуск сидера без создания дублей

- **WHEN** сидер запускается дважды подряд на одном и том же валидированном артефакте
- **THEN** число строк в `exercise_list`, их `id` и канонические поля после второго запуска идентичны результату первого запуска, а `id`-последовательность таблицы синхронизирована с `MAX(id)`

### Requirement: Единообразный HTTP-контракт gateway для определений упражнений

Gateway SHALL проксировать запросы `GET /api/v1/exercises/definitions/{exercise_id}` и `GET /api/v1/exercises/definitions/?ids=...` по HTTP в `exercises-service` с использованием переиспользуемого пула HTTP-соединений и MUST сохранять полный набор полей ответа `exercises-service` и коды ошибок (`400`, `404`) без потери метадаты.

#### Scenario: Получение полной карточки упражнения через gateway

- **WHEN** аутентифицированный клиент запрашивает `GET /api/v1/exercises/definitions/15` через `gateway`
- **THEN** `gateway` возвращает `200 OK` с полным JSON-объектом, включающим `target_muscles`, `synergist_muscles`, `movement_type`, `region`, `root_exercise_id`, `name_i18n`, `instructions`, `instruction_steps`, `image_url`, `gif_url` и `attribution`

#### Scenario: Сохранение статуса 404 для отсутствующего упражнения

- **WHEN** клиент запрашивает `GET /api/v1/exercises/definitions/999999` через `gateway`
- **THEN** `gateway` возвращает статус `404 Not Found` от `exercises-service`

### Requirement: Масштабирование внутренних потребителей на каталог 1 400+

Внутренние потребители MUST корректно работать при размере каталога более 1 000 записей без скрытого усечения на дефолтном `limit=50`: `user-max-service` SHALL загружать полную компактную метадату каталога, `plans-service` (`macro_engine`) SHALL использовать серверную фильтрацию `exercises-service`, а `agent-service` SHALL ограничивать базовый промпт слоем `catalog_tier=core` с довыборкой поиском, запрашивать метадату для анализа плана по `ids` и изолировать кеш по набору `available_equipment`.

#### Scenario: Расчёт анализа 1RM для нового extended-упражнения с ID выше 50

- **WHEN** пользователь имеет записи `user_max` для импортированного упражнения с `id = 500` и запрашивает анализ в `user-max-service`
- **THEN** `user-max-service` находит метадату упражнения `500` (`movement_type`, `region`, `equipment`, `target_muscles`, `synergist_muscles`) и включает его в расчёт без потери из-за лимита 50

#### Scenario: Выбор целевых упражнений в macro_engine через серверные фильтры

- **WHEN** `macro_engine` разрешает `selector` по `movement_type` и `muscle_group` на каталоге из 1 400+ упражнений
- **THEN** `plans-service` передаёт фильтры в query-параметры `exercises-service` и получает полный набор совпадающих ID без 30-кратного перебора всего каталога страницами по 50

#### Scenario: Изоляция кеша оборудования и компактный контекст в agent-service

- **WHEN** `agent-service` генерирует план сначала для `["bodyweight"]`, а затем для `["barbell", "dumbbells"]`, и выполняет `mass_edit` на каталоге из 1 400+ записей
- **THEN** каждый запрос генерации получает упражнения, соответствующие именно его списку оборудования (без отравления кеша), а контекст LLM ограничен `catalog_tier=core` и релевантными результатами поиска

### Requirement: Совместимость CDC-потока каталога с ClickHouse

ClickHouse CDC-слой для `exercise_list` (`raw.exercise_list_kafka`, `raw.exercise_list`, `analytics.dim_exercises`) SHALL принимать события `INSERT`/`UPDATE` с новыми колонками `exercise_list` (`external_source`, `external_id`, `equipment_detail`, `catalog_tier` и прочими новыми полями) без ошибок парсинга `JSONEachRow` и сохранять аналитические атрибуты в витрине.

#### Scenario: Прохождение события вставки расширенного упражнения через CDC

- **WHEN** Debezium публикует JSON-событие вставки строки `exercise_list` с новыми колонками (`external_source`, `external_id`, `equipment_detail`, `catalog_tier`, `name_i18n`, `instructions`, `attribution`) в топик `exercises-db.public.exercise_list`
- **THEN** ClickHouse успешно парсит сообщение (игнорируя неаналитические поля через `input_format_skip_unknown_fields = 1`) и отражает актуальную запись в `raw.exercise_list` и `analytics.dim_exercises`
