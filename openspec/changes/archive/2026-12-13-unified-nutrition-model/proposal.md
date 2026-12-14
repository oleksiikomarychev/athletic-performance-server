# Proposal: Unified Nutrition Model & Live PostgreSQL Migration

## Why

По принятому решению владельца (`docs/decisions/DEC-20261213-nutrition-unified-model-direction.md`) необходимо свести два разрозненных контура питания (`calendar_plans.nutrition_plan` JSON и дневник `workouts-service/supplements`) в единую доменную модель (сохраняя `DEC-20261112-shared-foods-personal-diets` и `DEC-20261112-postgresql-without-sqlite-fallback`), а также выполнить фактическую миграцию колонки `session_data.user_id` (`INTEGER` → `VARCHAR(128)`) на живой PostgreSQL БД `workout_supplements`.

## What Changes

- **Персональные цели питания (`NutritionTargetModel`):** добавить таблицу `nutrition_targets` в `supplements/models.py` (привязана к доверенному `user_id: String(128)` `unique=True`, поля `daily_calories`, `daily_proteins_g`, `daily_fats_g`, `daily_carbs_g`, `source_plan_id`, `notes`, `updated_at`), синхронизируемую из `calendar_plan.nutrition_plan` или задаваемую пользователем вручную.
- **Единый API (`supplements/routers.py`, `services.py`, `schemas.py`, `gateway/gateway_app/routes/workouts.py`):**
  - `GET /workouts/supplements/target` и `PUT /workouts/supplements/target` (чтение/обновление личной цели питания текущего пользователя).
  - `GET /workouts/supplements/overview?date=YYYY-MM-DD` — единая сводка дня: личная цель (`target`), фактические суммы за день (`actual_totals`: калории, белки, жиры, углеводы, число записей), остаток до цели (`remaining`) и список сессий дня (`sessions`).
  - Прокси-маршруты в `gateway/gateway_app/routes/workouts.py` для `/supplements/target` и `/supplements/overview`.
- **Миграция живой PostgreSQL БД (`supplements/migrate_supplements_pg.py`):**
  - Идемпотентный скрипт миграции PostgreSQL: `ALTER TABLE session_data ALTER COLUMN user_id TYPE VARCHAR(128) USING user_id::text`, `CREATE INDEX IF NOT EXISTS ix_session_data_user_id ON session_data (user_id)`, создание таблицы `nutrition_targets` (`CREATE TABLE IF NOT EXISTS ...`).
  - Применение миграции на локальной PostgreSQL БД `workout_supplements` и проверка реального CRUD по PostgreSQL (без SQLite).

## Capabilities

### New Capabilities
- `unified-nutrition-model`: персональные цели питания (`nutrition_targets`), единая дневная сводка `overview` (target vs actual vs remaining) и идемпотентная PostgreSQL-миграция `session_data.user_id` (`VARCHAR(128)`).

## Impact

- `services/workouts-service/workouts_service/supplements/{models,schemas,services,routers,migrate_supplements_pg}.py`
- `gateway/gateway_app/routes/workouts.py`
- `services/workouts-service/tests/test_unified_nutrition.py`
- Применимые контракты: `ACCESS`, `DATA`, `READY`, `COMPAT` (`DEC-20261213-nutrition-unified-model-direction`, `DEC-20261112-shared-foods-personal-diets`, `DEC-20261112-postgresql-without-sqlite-fallback`).
