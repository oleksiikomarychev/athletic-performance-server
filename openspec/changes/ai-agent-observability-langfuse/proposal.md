# Proposal

## Why

`agent-service` исполняет многошаговые AI-сценарии (WebSocket-чат `/chat/ws` и `/chat/simple`, `AgentExecutor` с экранными инструментами, 4-фазный FSM `ConversationGraph`, 5-этапную генерацию тренировочных планов и фоновые Celery-задачи в очередях `agent.llm` / `agent.tools`), но сейчас имеет только базовые счётчики Prometheus (`services/agent-service/agent_service/metrics.py`), `structlog` и Sentry (`libs/backend-common/backend_common/logging.py`). Из-за этого невозможно сквозно отследить, какой промпт, экранный контекст (`session_context`), выбор инструмента, LLM-ответ, число токенов, стоимость или сбой привели к конкретному результату у пользователя и в Celery-воркерах.

## What Changes

- Внедрить наблюдаемость AI-агентов в `agent-service` и `agent-celery-worker` на базе **Langfuse v3+** (OpenTelemetry-нативный Python SDK v3+) с привязкой трассировок к `user_id`, `session_id`, `correlation_id`, экрану приложения, режиму (`chat`, `tool_agent`, `fsm`, `staged_plan`, `mass_edit`, `avatar`), токенам, задержкам и ошибкам.
- Инструментировать все основные точки входа и LLM/tool-пути `agent-service`:
  - WebSocket `/chat/ws` (`EventDispatcher`, `MassEditActiveHandler`, `MassEditFlexHandler`, `FsmHandler`, `PlainChatHandler`, `ToolResultDispatcher`) и `/chat/simple` (`SimpleChatSession`);
  - общий рантайм LLM (`langchain_runtime.get_chat_llm`, `llm_wrapper.generate_structured_output`, синхронные вызовы `ConversationGraph.AutonomyManager`, `tool_agent.run_tools_agent`);
  - поэтапную генерацию планов (`plan_generation.py`), экранные инструменты (`screen_tools_builder.py`, `mass_edit.py`, `plan_analysis.py`, `macros_manager.py`, `macros_analysis.py`, `calendar_plans_recommender.py`, `history_analysis.py`, `user_max_analysis.py`, `coach_*_analysis.py`) и HTTP-вызовы генерации аватаров (`routers/avatars.py`);
  - сквозную передачу W3C OpenTelemetry trace context (`traceparent`) через Celery-очереди (`agent.llm`, `agent.tools`) из HTTP/WebSocket-продюсера в `plan_tasks.py` и `mass_edit_tasks.py` с гарантированным `flush()` после завершения задачи.
- Развернуть self-hosted стек **Langfuse v3+** (`langfuse-web`, `langfuse-worker`, `postgres-langfuse`, `rustfs`, выделенный или общий Redis с `maxmemory-policy noeviction` и `ClickHouse >= 24.3` с отдельной БД `langfuse` и `CLICKHOUSE_CLUSTER_ENABLED=false`) в `docker-compose.yml` под отдельным профилем наблюдаемости, с чёткой политикой изоляции от аналитического CDC-пайплайна (`raw` / `analytics`).
- Определить безопасный fail-open режим: отказ или отключение Langfuse не должен блокировать ответы WebSocket/HTTP, постановку или выполнение Celery-задач; чувствительные поля (токены Firebase, внутренние секреты, необязательные персональные данные) маскируются до отправки.

### Non-Goals

- Замена существующих Prometheus-метрик (`/metrics`), Sentry или структурных логов `structlog`.
- Изменение продуктовой логики генерации планов, массовой правки или экранных инструментов.
- Автоматическое добавление `agent-service` и всего аналитического/observability-стека в текущий `docker-compose.prod.yml` без отдельного решения по ресурсам Coolify-сервера (подготовлена совместимая схема и зафиксированы требования к Redis `noeviction` и памяти).
- Переход на Langfuse v4 (требующий ClickHouse 25.12+) и перенос существующего CDC-пайплайна на новую версию ClickHouse без предварительной проверки совместимости Kafka Engine.
- Полноценный офлайн/онлайн eval-контур (LLM-as-a-judge / датасеты регрессии): в этом change закладываются trace/observation/score-примитивы и семантика оценок, но набор продуктовых eval-сценариев выносится в отдельный change.

### Согласованный объём vs предложения и открытые продуктовые вопросы

На момент создания change владельцем запрошен анализ агентского workflow, изучение документации Langfuse v3+ / ClickHouse и формирование плана интеграции; продуктовые и инфраструктурные решения ниже **предложены** и требуют подтверждения перед `apply`:

1. **Инфраструктура ClickHouse (локально и prod):** обновлять ли существующий контейнер `clickhouse/clickhouse-server:24.1` в `docker-compose.yml` до `24.8` LTS (минимальное требование Langfuse v3 — `24.3+`) с совместным использованием через отдельную БД `CLICKHOUSE_DB=langfuse`, или поднимать отдельный изолированный контейнер ClickHouse для Langfuse (чтобы не затрагивать CDC-пайплайн на `24.1`)?
2. **Политика хранения PII и `purge`:** передавать ли в Langfuse исходный `user_id` (Firebase UID) или детерминированный псевдоним (HMAC/SHA-256) для согласованности с `/internal/users/{user_id}/purge` (`services/agent-service/agent_service/routers/internal_purge.py`), и маскировать ли тексты пользовательских сообщений/заметок при отправке в трассы?
3. **Политика Redis в production:** в `docker-compose.prod.yml` сейчас задан Redis с `--maxmemory 128mb --maxmemory-policy volatile-lru`, тогда как Langfuse v3 (BullMQ) требует `maxmemory-policy noeviction` (как в `docker-compose.yml`). Требуется подтвердить выделение отдельного Redis/Valkey для Langfuse или пересмотр политики production Redis при развёртывании.
4. **Object storage и retention:** объектное хранилище в Compose — **локальный RustFS** (`rustfs/rustfs:latest`, S3-совместимый API с path-style, bucket `langfuse`; согласовано владельцем), в production — внешний S3-совместимый bucket либо локальный RustFS; остаётся выбрать срок TTL хранения трасс в ClickHouse (например, 30/90 дней) и политику семплирования (`1.0` для `agent-service` по умолчанию или настраиваемый `LANGFUSE_SAMPLE_RATE`).
5. **Стоимость моделей (Gemini / Fireworks):** утвердить ведение таблицы цен в Langfuse (`Settings > Models`) для `gemini-2.5-flash-lite` и используемых моделей Fireworks.

## Capabilities

### New Capabilities

- `agent-observability-tracing`: сквозная трассировка LLM-вызовов, цепочек инструментов, диалоговых сессий и фоновых Celery-задач `agent-service` в Langfuse v3+ (OpenTelemetry) с соблюдением fail-open, маскирования чувствительных данных и атрибуции по сессии/экрану/операции.
- `langfuse-clickhouse-stack`: инфраструктурная конфигурация self-hosted Langfuse v3+ (Web, Worker, PostgreSQL, RustFS/S3, Redis `noeviction`, ClickHouse `>= 24.3` с изолированной БД `langfuse`), проверка готовности зависимостей и изоляция от аналитического CDC-слоя.

### Modified Capabilities

Нет (существующие specs `plan-application`, `plan-schedule-changes`, `applied-plan-mass-edit` не меняют продуктовых требований).

## Impact

- **Область на карте возможностей** ([system-map.md](../../../docs/architecture/system-map.md)):
  - `AI / контекст и действия агента` (`services/agent-service`): основной контур инструментирования.
  - `CDC / репликация и витрины` (`analytics/clickhouse`, `docker-compose.yml` профиль `analytics`): затронута версия и конфигурация общего сервиса `clickhouse`, если выбирается совместный инстанс (`24.1` -> `24.8` LTS).
  - `RUNTIME / запуск, конфигурация и очереди` (`docker-compose.yml`, `.env.example`, `agent_service/config.py`, `agent_service/celery_app.py`, `libs/backend-common/backend_common/celery_utils.py`): новые env-переменные, профили Compose, передача OTel-контекста в Celery.
- **Прямые потребители и границы**:
  - Внешние клиенты (Flutter, WebSocket `/chat/ws`, `/chat/simple`, REST через `gateway`) — наблюдаемый функциональный контракт не меняется; трассировка прозрачна и fail-open.
  - Внутренние Celery-воркеры (`agent-celery-worker`, очереди `agent.llm`, `agent.tools`) — принимают опциональный W3C `traceparent` в метаданных/аргументах задачи с сохранением обратной совместимости (COMPAT) при его отсутствии.
  - Langfuse Web/Worker (OTLP `/api/public/otel`) -> S3/RustFS + Redis BullMQ -> ClickHouse (`langfuse.*`) + Postgres (`langfuse`).
- **Связанные решения и edge cases**:
  - [DEC-20261112-capability-readiness-contract.md](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md) (READY): зависимость наблюдаемости от Langfuse/ClickHouse/Redis/RustFS не должна ломать основные операции агента при отказе/отключении Langfuse.
  - [DEC-20261112-operation-execution-contract.md](../../../docs/decisions/DEC-20261112-operation-execution-contract.md) (EXEC): трассировка фиксирует фактический исход tool-вызовов и ошибок зависимостей без подмены статуса операции.
  - [DEC-20261112-data-semantics-contract.md](../../../docs/decisions/DEC-20261112-data-semantics-contract.md) (DATA): точная семантика `trace_id`, `session_id`, `user_id`, токенов (`input`/`output`/`total`) и стоимости, без смешивания с CDC-витринами `analytics.*`.
  - [DEC-20261112-access-contract.md](../../../docs/decisions/DEC-20261112-access-contract.md) (ACCESS): трассировка не расширяет полномочия и не экспонирует секреты (`INTERNAL_GATEWAY_SECRET`, Firebase JWT, API-ключи) и несанкционированные данные тренера/спортсмена; учёт `/internal/users/{user_id}/purge`.
  - [DEC-20261112-event-delivery-contract.md](../../../docs/decisions/DEC-20261112-event-delivery-contract.md) (EVENT): асинхронная буферизация и батчинг OTel-спанов, `flush()` в Celery-воркерах, требование `noeviction` в Redis BullMQ для предотвращения тихой потери событий в Langfuse Worker.
  - [DEC-20261112-contract-compatibility.md](../../../docs/decisions/DEC-20261112-contract-compatibility.md) (COMPAT): обратная совместимость формата Celery-задач (опциональный `otel_carrier` в payload/headers) и совместимость ClickHouse при обновлении `24.1` -> `24.8` с текущими таблицами `raw.*` / `analytics.*`.
  - [EC-20261112-cleanup-retry-logger.md](../../../docs/edge-cases/EC-20261112-cleanup-retry-logger.md) и OBS-07/08/10 из `system-map.md`: учтены риски изоляции тестов `test_agent_service.py` (OBS-10) и расхождения `docker-compose.yml` vs `docker-compose.prod.yml` (OBS-07). Отдельных edge cases по Langfuse в каталоге `docs/edge-cases/` нет.
- **Применимость шести семейств контрактов**:
  - **READY**: применимо — явные режимы `disabled` / `degraded` / `ready`, fail-open при недоступности Langfuse.
  - **EVENT**: применимо — асинхронная доставка OTel-спанов, передача контекста в Celery, `flush()`, Redis `noeviction` для BullMQ и сохранность сырых событий в RustFS/S3.
  - **DATA**: применимо — корректная семантика `session_id`/`user_id`/токенов/стоимости и изоляция БД `langfuse` от `raw`/`analytics`.
  - **ACCESS**: применимо — исключение утечки токенов/секретов, псевдонимизация или учёт purge для `user_id`, разграничение доступа к UI Langfuse и ClickHouse.
  - **COMPAT**: применимо — опциональный `otel_carrier` в Celery-задачах, совместимость версий ClickHouse (`>= 24.3` / `24.8` LTS) с текущим CDC.
  - **EXEC**: применимо частично — наблюдаемость отражает реальный успех/ошибку шага и не скрывает сбои агента, а сбой самой телеметрии не меняет исход бизнес-операции.
