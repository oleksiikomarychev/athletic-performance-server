-- ClickHouse Migration: Expand exercise_list CDC schema and analytics.dim_exercises
-- Применять для существующих инстансов ClickHouse ДО запуска Alembic-миграции
-- расширения таблицы exercise_list в PostgreSQL, чтобы Kafka JSONEachRow игнорировал
-- новые неаналитические поля (image_url, gif_url, media_id, attribution, name_i18n,
-- aliases, instructions, instruction_steps, search_text и будущие колонки).

-- 1. Добавить новые аналитические колонки в raw.exercise_list
ALTER TABLE raw.exercise_list
    ADD COLUMN IF NOT EXISTS external_source Nullable(String) AFTER synergist_muscles;
ALTER TABLE raw.exercise_list
    ADD COLUMN IF NOT EXISTS external_id Nullable(String) AFTER external_source;
ALTER TABLE raw.exercise_list
    ADD COLUMN IF NOT EXISTS equipment_detail Nullable(String) AFTER external_id;
ALTER TABLE raw.exercise_list
    ADD COLUMN IF NOT EXISTS catalog_tier LowCardinality(Nullable(String)) AFTER equipment_detail;

-- 2. Добавить новые аналитические колонки в analytics.dim_exercises
ALTER TABLE analytics.dim_exercises
    ADD COLUMN IF NOT EXISTS external_source Nullable(String) AFTER synergist_muscles;
ALTER TABLE analytics.dim_exercises
    ADD COLUMN IF NOT EXISTS external_id Nullable(String) AFTER external_source;
ALTER TABLE analytics.dim_exercises
    ADD COLUMN IF NOT EXISTS equipment_detail Nullable(String) AFTER external_id;
ALTER TABLE analytics.dim_exercises
    ADD COLUMN IF NOT EXISTS catalog_tier LowCardinality(Nullable(String)) AFTER equipment_detail;

-- 3. Остановить и удалить материализованное представление перед пересозданием Kafka-таблицы
DROP VIEW IF EXISTS raw.exercise_list_mv;

-- 4. Удалить старую Kafka-таблицу raw.exercise_list_kafka
DROP TABLE IF EXISTS raw.exercise_list_kafka;

-- 5. Пересоздать raw.exercise_list_kafka с новыми колонками и input_format_skip_unknown_fields = 1
CREATE TABLE IF NOT EXISTS raw.exercise_list_kafka
(
    id                Int32,
    name              String,
    muscle_group      Nullable(String),
    equipment         Nullable(String),
    movement_type     Nullable(String),
    region            Nullable(String),
    root_exercise_id  Nullable(Int32),
    target_muscles    Nullable(String),
    synergist_muscles Nullable(String),
    external_source   Nullable(String),
    external_id       Nullable(String),
    equipment_detail  Nullable(String),
    catalog_tier      LowCardinality(Nullable(String)),
    __op              LowCardinality(String),
    __source_ts_ms    Int64
)
ENGINE = Kafka
SETTINGS
    kafka_broker_list = 'kafka:29092',
    kafka_topic_list = 'exercises-db.public.exercise_list',
    kafka_group_name = 'clickhouse_exercises_exercise_list',
    kafka_format = 'JSONEachRow',
    kafka_num_consumers = 1,
    input_format_skip_unknown_fields = 1;

-- 6. Пересоздать материализованное представление с явным списком колонок
CREATE MATERIALIZED VIEW IF NOT EXISTS raw.exercise_list_mv TO raw.exercise_list AS
SELECT
    id,
    name,
    muscle_group,
    equipment,
    movement_type,
    region,
    root_exercise_id,
    target_muscles,
    synergist_muscles,
    external_source,
    external_id,
    equipment_detail,
    catalog_tier,
    __op,
    __source_ts_ms
FROM raw.exercise_list_kafka;
