# DEC-20261213-nutrition-unified-model-direction: объединение моделей питания в отдельном change

- Статус: accepted
- Дата: 2026-12-13
- Область / сервисы: nutrition; `plans-service` (`calendar_plans.nutrition_plan`), `workouts-service` (`supplements/session_data`), `workoutapp_clients/flutter_app`
- Связи: [DEC-20261112-shared-foods-personal-diets](DEC-20261112-shared-foods-personal-diets.md), [DEC-20261112-postgresql-without-sqlite-fallback](DEC-20261112-postgresql-without-sqlite-fallback.md), [nutrition-supplements-boundary](../../openspec/changes/nutrition-supplements-boundary/proposal.md), [change-roadmap](../architecture/change-roadmap.md)
- Кем и когда согласовано: владелец проекта в чате 2026-12-13
- Основание: ответ владельца — «Свести всё питание в единую модель в отдельном будущем change».
- Заменяет / заменено: — (дополняет `DEC-20261112-shared-foods-personal-diets`)

## Контекст

В приложении исторически существуют два независимых контура питания:
1. JSON-поле `nutrition_plan` внутри `calendar_plans` (`plans-service`, экран `NutritionPlanActive`).
2. Таблицы `food` / `supplements` / `medications` / `session_data` в `workouts-service/supplements` (экраны `NutritionPlansList`, `NutritionPlanCreate`, `NutritionPlanDetail`).

Текущий change `nutrition-supplements-boundary` закрыл маршрутизацию, отказ от SQLite и персональную изоляцию `session_data`, но оставил два контура несвязанными.

## Решение

Не закреплять постоянное разделение на две несвязанные модели питания; вместо этого свести `nutrition_plan` плана и дневник питания/добавок в **единую доменную модель** в отдельном будущем OpenSpec change (сохраняя принятое правило `DEC-20261112-shared-foods-personal-diets`: продукты общие, рационы персональные).

Конкретная схема единой модели, миграция существующих записей и права доступа тренера к рациону определяются в будущем change.

## Альтернативы и причины

- Закрепить постоянное разделение (`nutrition_plan` как read-only таргет + отдельный дневник) отклонено в пользу единой модели, чтобы избежать дублирования контрактов и расхождения данных.
- Заморозить модуль без дальнейшего развития отклонено: владелец планирует развивать единый контур питания.

## Последствия

- В текущих changes не добавляются новые костыльные мосты между `calendar_plans.nutrition_plan` и `supplements`.
- Будущий OpenSpec change (`align-nutrition-record-semantics` в `docs/architecture/change-roadmap.md`) должен опираться на это решение.

## Проверка и пересмотр

Пересматривается только при смене продуктового решения по модулю питания. На момент записи код и миграции единой модели не создавались.
