# ai-usage-quotas Specification

## Purpose

Определяет контроль прав подписок `AISubscribe` и `CoachPro`, учёт конфигурируемой месячной демо-квоты `Freemium` на всех платных AI-поверхностях `agent-service`, сохранение бесплатности неинференсных операций и fail-closed защиту при сбоях зависимости.

## ADDED Requirements

### Requirement: Контроль прав и месячных квот AI на платных контурах agent-service
Система SHALL проверять права пользователя и инкрементировать месячный счётчик `ai_usage_counters` (UTC `YYYY-MM`) перед запуском LLM/image-инференса в `/chat/ws`, `/chat/simple`, `/training-plans/generate-plan*`, LLM-шагах `/agent/plan-mass-edit*` и `/avatars/generate`. `Freemium` SHALL ограничиваться демо-квотой, а `AISubscribe` и `CoachPro` SHALL снимать демо-лимиты в рамках конфигурируемого защитного потолка `PAID_AI_FAIR_USE_*`.

#### Scenario: Пользователь Freemium расходует демо-квоту и получает детерминированный отказ при исчерпании
- **WHEN** пользователь на тарифе `Freemium` выполняет запросы генерации плана или AI-чата до исчерпания месячного лимита и затем отправляет следующий запрос сверх лимита
- **THEN** запросы в пределах лимита выполняются с атомарным инкрементом счётчика `ai_usage_counters`, а запрос сверх лимита отклоняется до вызова LLM с кодом `402`/`429` (`AI_QUOTA_EXCEEDED`) для HTTP или структурированным событием ошибки `AI_QUOTA_EXCEEDED` для WebSocket

#### Scenario: Подписка AISubscribe или CoachPro снимает бесплатный лимит AI с учётом fair-use
- **WHEN** пользователь с активным `AISubscribe` либо `CoachPro` запускает генерацию плана, LLM mass-edit, AI-чат или генерацию AI-аватара сверх бесплатной квоты (в пределах `PAID_AI_FAIR_USE_*`)
- **THEN** операция выполняется с инкрементом `ai_usage_counters` без ошибки `AI_QUOTA_EXCEEDED`, а при превышении защитного потолка `PAID_AI_FAIR_USE_*` запрос отклоняется с `429` (`AI_FAIR_USE_LIMIT_EXCEEDED`)

#### Scenario: Тренерские AI-инструменты требуют прав тренера на выбранного атлета
- **WHEN** тренер вызывает портфельный AI-анализ (`coach_athletes`) или AI-инструмент на экране `coach_athlete_plan`
- **THEN** `agent-service` проверяет как право доступа к AI (`CoachPro` / квота), так и активный незамороженный доступ к атлету через `crm-service`, отклоняя доступ к чужим или замороженным атлетам

### Requirement: Незаблокированность бесплатных операций чтения и применения аватара
Система SHALL не применять пейволл `AISubscribe` и не расходовать AI-квоту на без-LLM операциях: `POST /avatars/apply`, `GET /avatars/{uid}.png`, `GET /training-plans/tasks/{task_id}`, детерминированное применение диффа/сдвига в WebSocket (`mass_edit_apply`, `schedule_shift_apply`) и служебные события (`ping`, `context`).

#### Scenario: Чтение и сохранение аватара и применение диффа работают при исчерпанной квоте AI
- **WHEN** пользователь `Freemium` с исчерпанной месячной квотой AI вызывает `POST /avatars/apply`, `GET /avatars/{uid}.png` либо отправляет `mass_edit_apply`, `schedule_shift_apply` или `ping` в WebSocket
- **THEN** операции выполняются успешно без списания AI-квоты и без ошибки `AI_QUOTA_EXCEEDED`

### Requirement: Fail-closed проверка прав AI при недоступности сервиса подписок
Система SHALL работать в режиме fail-closed при недоступности `accounts-service` (если нет валидного локального кэша прав) и SHALL NOT допускать обход квоты через подмену `user_id` в payload или WebSocket-контексте.

#### Scenario: Отказ запуска инференса при недоступности проверки подписки
- **WHEN** пользователь вызывает платный AI-эндпоинт, а `accounts-service` недоступен и валидный кэш прав отсутствует
- **THEN** `agent-service` отклоняет запуск инференса с явной ошибкой зависимости (`503` по HTTP или ошибкой `SUBSCRIPTION_CHECK_UNAVAILABLE` по WebSocket) без вызова внешнего LLM/HF API
