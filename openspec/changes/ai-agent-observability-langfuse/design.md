# Design

## Context

### Текущий агентский workflow (`services/agent-service` и `agent-celery-worker`)

По коду `services/agent-service/` выделяются четыре основных входных контура и три типа LLM-исполнения:

1. **WebSocket `/chat/ws`** ([main.py](../../../../services/agent-service/agent_service/main.py)):
   - Аутентификация по Firebase JWT в query-параметре `token`; назначается `session_id = str(uuid4())`.
   - `EventDispatcher.dispatch` ([event_dispatcher.py](../../../../services/agent-service/agent_service/services/event_dispatcher.py)) обрабатывает:
     - `context`: обновляет `session_context` (`screen`, `selection`, `entities`, `default_mass_edit_target`, `calendar_plan_id`, `applied_plan_id`).
     - `mass_edit_apply` / `schedule_shift_apply`: прямые вызовы `apply_applied_mass_edit_to_plan` / `shift_applied_plan_schedule` (без LLM).
     - `message` -> `MessageCommandParser` ([message_command_parser.py](../../../../services/agent-service/agent_service/services/message_command_parser.py)):
       - `/mass-edit` (`MassEditActiveHandler`) и `/mass_edit` (`MassEditFlexHandler`) в [message_handlers.py](../../../../services/agent-service/agent_service/services/message_handlers.py): ставят Celery-задачи (`execute_applied_mass_edit_task`, `execute_mass_edit_agent_task`) в очередь `agent.tools` и опрашивают `AsyncResult` каждые 1.5с.
       - `@fsm_plan_generator` / `mode == "fsm"` (`FsmHandler`): запускает `fsm_plan_generator` ([conversation_graph.py](../../../../services/agent-service/agent_service/services/conversation_graph.py)). `ConversationGraph` проходит состояния `COLLECT_GOALS -> COLLECT_CONSTRAINTS -> COLLECT_PREFERENCES -> GENERATE`, вызывая `AutonomyManager` (`extract_user_data`, `is_state_complete`, `generate_question`, `validate_user_data`) через **синхронный** `self.llm.invoke(...)`, а затем `generate_training_plan_with_summary` и `save_plan_to_plans_service`.
       - `PLAIN` (`PlainChatHandler`): если задан `screen`, `ScreenToolsBuilder.build` ([screen_tools_builder.py](../../../../services/agent-service/agent_service/services/screen_tools_builder.py)) формирует экранный набор `ToolSpec` и резолвит inline-ссылки (`entity_resolver.py`), после чего `run_tools_agent` ([tool_agent.py](../../../../services/agent-service/agent_service/services/tool_agent.py)) запускает `AgentExecutor` (`create_tool_calling_agent`, `max_iterations=5`). Результат обрабатывает `ToolResultDispatcher` ([tool_result_dispatcher.py](../../../../services/agent-service/agent_service/services/tool_result_dispatcher.py)), который для аналитических инструментов (`analyze_plan_macros`, `analyze_user_max_data`, `analyze_completed_workouts`, `analyze_coach_athletes_portfolio`) повторно вызывает `simple_chat_generator`. Если инструменты не сработали, сообщение уходит в `simple_chat_generator` ([simple_chat.py](../../../../services/agent-service/agent_service/services/simple_chat.py)).
2. **WebSocket `/chat/simple`** ([main.py](../../../../services/agent-service/agent_service/main.py)):
   - Прямой диалог через `SimpleChatSession` (`self._llm.ainvoke(messages)`, история до 30 реплик).
3. **HTTP REST + Celery** ([training_plans.py](../../../../services/agent-service/agent_service/routers/training_plans.py), [plan_mass_edit.py](../../../../services/agent-service/agent_service/routers/plan_mass_edit.py), [plan_tasks.py](../../../../services/agent-service/agent_service/tasks/plan_tasks.py), [mass_edit_tasks.py](../../../../services/agent-service/agent_service/tasks/mass_edit_tasks.py)):
   - Очередь `agent.llm`: 5-этапная генерация планов в [plan_generation.py](../../../../services/agent-service/agent_service/services/plan_generation.py) (`_generate_outline_staged` -> `_build_staged_skeleton` -> `_generate_headers_staged` -> `_generate_sets_staged` -> детерминистская валидация/auto-fixes -> `_generate_summary_and_rationale_staged` -> сохранение в PostgreSQL `generated_plans` и уведомления `plans-service` / `rpe-service`), с локальным rate-limiter (`_GENAI_RATE_LIMIT_SEMAPHORE`, `_GENAI_RATE_LIMIT_HISTORY`). В `plan_tasks.py` используется `_run_async`, который при наличии активного event loop запускает `asyncio.run` через `ThreadPoolExecutor`.
   - Очередь `agent.tools`: прямая и агентская массовая правка (`execute_mass_edit_task`, `execute_mass_edit_agent_task`, `execute_applied_mass_edit_task`, `execute_applied_schedule_shift_task`).
4. **HTTP генерация аватаров** ([avatars.py](../../../../services/agent-service/agent_service/routers/avatars.py)):
   - Прямой вызов HuggingFace Router API через `httpx.AsyncClient` (без LangChain).

### Текущий LLM-рантайм и наблюдаемость

- Зависимости ([pyproject.toml](../../../../services/agent-service/pyproject.toml)): `langchain==0.3.0`, `langchain-google-genai`, `langchain-openai` (для Fireworks AI), `google-genai==1.42.0`, `pydantic-ai==0.0.15` (в коде пока не используется), `celery[redis]==5.4.0`, `structlog`, `asgi-correlation-id`, `prometheus-fastapi-instrumentator`, `sentry-sdk[fastapi]==2.0.0`.
- В `langchain_runtime.py` (`get_chat_llm`) и `llm_wrapper.py` (`generate_structured_output`) централизованы почти все LLM-вызовы (`gemini-2.5-flash-lite` по умолчанию и `fireworks`).
- В `docker-compose.yml` уже есть:
  - `redis` (`redis:7-alpine`, `--maxmemory 2gb --maxmemory-policy noeviction`);
  - `clickhouse` (`clickhouse/clickhouse-server:24.1`, профиль `analytics`) с базами `raw` (Debezium Kafka Engine + `ReplacingMergeTree`, включая `raw.generated_plans`) и `analytics` (витрины);
  - `prometheus` и `grafana` (профиль `monitoring`).
- В `docker-compose.prod.yml` (Coolify) `agent-service`, `agent-celery-worker` и `clickhouse` отсутствуют, а `redis` настроен как `--maxmemory 128mb --maxmemory-policy volatile-lru`.

### Выводы из документации Langfuse v3+ и ClickHouse

- **Архитектура self-hosted Langfuse v3+**: состоит из `langfuse-web` (UI, REST API, OTLP-приёмник `/api/public/otel`), `langfuse-worker` (асинхронная обработка и запись в ClickHouse), `postgres` (метаданные проектов, ключей, пользователей, промптов), `redis` (BullMQ + кеш), `rustfs`/S3 (обязательное хранение сырых payload'ов перед постановкой ссылки в Redis) и `clickhouse` (трассы, наблюдения, оценки).
- **Требования к ClickHouse**: для Langfuse v3 минимальная версия — **ClickHouse 24.3+** (для Langfuse v4 — 25.12+). Текущий `clickhouse/clickhouse-server:24.1` в `docker-compose.yml` ниже минимума. Для одиночного узла без ZooKeeper/ClickHouse Keeper обязательно `CLICKHOUSE_CLUSTER_ENABLED=false`, HTTP-порт `8123` (`CLICKHOUSE_URL`) и Native TCP `9000` (`CLICKHOUSE_MIGRATION_URL`). Начиная с Langfuse `v3.6.0+` поддерживается изолированная база `CLICKHOUSE_DB=langfuse` с отдельным пользователем и правами DDL/DML на `langfuse.*` + `SELECT` на `system.parts` и `system.mutations`.
- **Требования к Redis**: BullMQ в Langfuse v3 **критически требует `maxmemory-policy noeviction`** (иначе LRU-вытеснение ключей/блокировок приводит к тихой потере трасс и ошибкам блокировок воркера).
- **Langfuse Python SDK v3+ (OpenTelemetry-native)**:
  - Использует `opentelemetry-api` / `opentelemetry-sdk` и отправляет спаны на `/api/public/otel`.
  - Предоставляет `@observe()`, `get_client()`, `start_as_current_observation(as_type=...)`, `propagate_attributes(user_id=..., session_id=..., tags=..., metadata=...)`, а также `langfuse.langchain.CallbackHandler`, который автоматически вкладывает шаги LangChain (`AgentExecutor`, `ChatGoogleGenerativeAI`, `ChatOpenAI`, `invoke`/`ainvoke`) в активный OTel-спан.
  - В `asyncio` контекст распространяется автоматически, но **не пересекает границы процессов (Celery)** и **потоки `ThreadPoolExecutor` без явного копирования контекста**. Для Celery необходима передача W3C `traceparent` через `TraceContextTextMapPropagator` и вызов `langfuse.flush()` в завершении задачи.

## Goals / Non-Goals

**Goals:**
- Обеспечить сквозную трассировку каждого AI-запроса и Celery-задачи в `agent-service` через Langfuse Python SDK v3+ (OTel) без изменения бизнес-логики ответов пользователю.
- Проектировать иерархию трасс так, чтобы каждый ход диалога в `/chat/ws` и `/chat/simple` был отдельной трассой, объединённой `session_id` в Langfuse Sessions, а фоновые Celery-задачи продолжали родительский `trace_id`.
- Спроектировать безопасное self-hosted развёртывание Langfuse v3+ с ClickHouse (`>= 24.3`, целевой таргет `24.8` LTS или отдельный контейнер), PostgreSQL, Redis (`noeviction`) и MinIO/S3 в профиле Compose.
- Обеспечить выполнение контрактов `READY`, `EVENT`, `DATA`, `ACCESS`, `COMPAT` и `EXEC` из [docs/decisions/](../../../../docs/decisions/README.md).

**Non-Goals:**
- Изменение функциональных ответов WebSocket/HTTP, переписывание `AgentExecutor` на LangGraph или миграция на `pydantic-ai`.
- Замена Prometheus (`/metrics`), Sentry или `structlog` (вместо этого `correlation_id` связывает логи, Sentry и Langfuse-трассы).
- Развёртывание Langfuse v4 (ClickHouse 25.12+) в этом change.

## Decisions

### 1. Инфраструктура Langfuse v3+ и ClickHouse (`langfuse-clickhouse-stack`)

#### 1.1. Состав сервисов в `docker-compose.yml` (профиль `observability`)
Добавить в `docker-compose.yml` сервисы под профилем `observability` (либо совместный профиль `analytics,observability` для ClickHouse):
- `langfuse-web` (`langfuse/langfuse:3`, порт `3001:3000` чтобы не конфликтовать с `grafana` на `3000`, или настраиваемый `${LANGFUSE_PORT:-3001}`).
- `langfuse-worker` (`langfuse/langfuse-worker:3`).
- `postgres-langfuse` (`postgres:16-alpine`, отдельный volume `postgres_langfuse_data`, не смешивается с БД доменных сервисов).
- `rustfs` (`rustfs/rustfs:latest`, порты `9000` S3 API и `9001` web console, `RUSTFS_CONSOLE_ENABLE=true`, `RUSTFS_VOLUMES=/data`) + одноразовый init-контейнер для создания bucket `langfuse` для обязательного S3-хранилища сырых событий/вложений (`LANGFUSE_S3_ENDPOINT=http://rustfs:9000`, `LANGFUSE_S3_PATH_STYLE_ENABLED=true`, бакеты `event/media/batch` = `langfuse`; в prod при необходимости заменяется на управляемый S3/R2/GCS через env).
- `redis-langfuse` (`redis:7-alpine --appendonly yes --maxmemory 512mb --maxmemory-policy noeviction`) **или** переиспользование локального `redis` (который уже имеет `noeviction` и `2gb` в `docker-compose.yml`). Для производственного окружения (`docker-compose.prod.yml`), где общий `redis` настроен как `128mb volatile-lru`, **обязателен** выделенный `redis-langfuse` с `noeviction`, чтобы не смешивать кеш/Celery с очередью BullMQ и не потерять события.

#### 1.2. Стратегия по ClickHouse (`24.1` -> `24.8` LTS vs отдельный контейнер)
Так как текущий `clickhouse` в `docker-compose.yml` использует `clickhouse/clickhouse-server:24.1`, а Langfuse v3 требует `>= 24.3`:
- **Вариант A (рекомендуемый при подтверждении владельца):** обновить образ `clickhouse` до `clickhouse/clickhouse-server:24.8` (LTS), предварительно проверив `system.warnings` и совместимость `Kafka` engine + `ReplacingMergeTree` в `analytics/clickhouse/init/*` на тестовом стенде. Для Langfuse создать в init-скрипте отдельную базу `CREATE DATABASE IF NOT EXISTS langfuse`, отдельного пользователя `langfuse` с правами `ALL ON langfuse.*` и `SELECT ON system.parts`, `SELECT ON system.mutations`, задать `CLICKHOUSE_DB=langfuse` и `CLICKHOUSE_CLUSTER_ENABLED=false`. Это экономит RAM на сервере (важно для Hetzner/Coolify, где у сервисов лимиты по `512m`) и держит один ClickHouse для эксплуатации.
- **Вариант B (максимальная изоляция без риска для CDC, выбран для локальной конфигурации без изменения `analytics`):** оставить аналитический `clickhouse:24.1` исключительно под профилем `analytics`, а под профилем `observability` поднять отдельный `clickhouse-langfuse` (`clickhouse/clickhouse-server:24.8`) с собственным volume `clickhouse_langfuse_data`. Это полностью исключает влияние миграций/нагрузки Langfuse на CDC-витрины `raw`/`analytics`, ценой дополнительного потребления ~1–2 GiB RAM.

Для локального стека Compose в рамках безопасного аддитивного изменения используется Вариант B (изолированный `clickhouse-langfuse:24.8`); объединение с аналитическим инстансом возможно позже после проверки CDC на 24.8. В обоих вариантах задаются:
- `CLICKHOUSE_CLUSTER_ENABLED=false` (одиночный узел без Keeper);
- `CLICKHOUSE_DB=langfuse`;
- `CLICKHOUSE_URL=http://<host>:8123` и `CLICKHOUSE_MIGRATION_URL=clickhouse://<host>:9000`;
- ограничение ресурсов и TTL/политика очистки (`LANGFUSE_RETENTION_DAYS` или ClickHouse TTL на таблицах трасс после согласования).

### 2. Архитектура инструментирования `agent-service` и `agent-celery-worker`

#### 2.1. Модуль `agent_service/observability.py` и жизненный цикл (READY, fail-open)
Создать единый модуль инициализации и хелперов наблюдаемости:
- Конфигурация в `agent_service/config.py`:
  - `LANGFUSE_ENABLED: bool = False` (по умолчанию выключено, чтобы не ломать существующие локальные тесты и запуск без стека наблюдаемости);
  - `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` (по умолчанию `http://langfuse-web:3000` в Docker-сети);
  - `LANGFUSE_TRACING_ENVIRONMENT` (из `APP_ENV`);
  - `LANGFUSE_SAMPLE_RATE: float = 1.0`;
  - `LANGFUSE_MASK_IO: bool = False` (опциональное полное редактирование пользовательского контента);
  - `LANGFUSE_USER_ID_HASH_SECRET: str | None = None` (если включена псевдонимизация `user_id` через HMAC-SHA256);
  - `LANGFUSE_FLUSH_TIMEOUT_SECONDS: float = 2.0`.
- Вспомогательные функции:
  - `is_observability_active() -> bool`: проверяет `LANGFUSE_ENABLED` и наличие непустых `LANGFUSE_PUBLIC_KEY` и `LANGFUSE_SECRET_KEY`. При отсутствии хотя бы одного — режим `disabled` (zero network I/O, заглушки контекст-менеджеров).
  - `get_observability_status() -> dict`: статус для диагностических логов/отдельного readiness-индикатора (`disabled` / `degraded` / `ready`) без блокировки `/health` основных бизнес-операций.
  - `create_langchain_callback_handler()` -> возвращает `langfuse.langchain.CallbackHandler()` при активной телеметрии или `None`.
  - `mask_sensitive_data(data)` -> передаётся в `Langfuse(mask=...)`: рекурсивно редактирует ключи `token`, `authorization`, `x-internal-secret`, `api_key`, `password`, `secret`, Bearer-строки и Firebase JWT; при `LANGFUSE_MASK_IO=true` скрывает сырые тексты пользовательских сообщений, оставляя структуру/длины/ошибки.
  - Все операции трассировки оборачиваются в безопасные обёртки: исключение при инициализации, записи атрибутов или `flush()` перехватывается, логируется в `structlog` без секретов и никогда не прерывает бизнес-код (`EXEC` / `READY`).

#### 2.2. Иерархия трасс по каждому агентскому workflow

```
[WebSocket /chat/ws] 1 сообщение = 1 Trace (grouped by session_id)
 ├── EventDispatcher._handle_message (root span, tags=[screen, mode])
 │    ├── Case /mass-edit, /mass_edit:
 │    │    ├── span: enqueue_mass_edit_task (injects W3C traceparent in Celery headers)
 │    │    └── span: stream_celery_progress (ws status events -> final result)
 │    │         └── [Async in agent-celery-worker, SAME trace_id]
 │    │              ├── root span: celery.execute_applied_mass_edit_task / agent_task
 │    │              ├── span: entity_resolver.build_applied_mass_edit_filter_hints
 │    │              ├── generation/chain: generate_applied_mass_edit_command (CallbackHandler)
 │    │              └── tool span: workouts-service HTTP apply/preview
 │    ├── Case @fsm_plan_generator / mode == "fsm":
 │    │    └── span: fsm_plan_generator (ConversationGraph)
 │    │         ├── span+generation: extract_user_data (sync llm.invoke + CallbackHandler)
 │    │         ├── span+generation: is_state_complete (sync llm.invoke + CallbackHandler)
 │    │         ├── span+generation: generate_question / validate_user_data
 │    │         └── (on GENERATE) staged plan_generation spans + save_plan_to_plans_service
 │    └── Case PLAIN:
 │         ├── span: screen_tools_builder.build (incl. entity_resolver)
 │         ├── agent span: run_tools_agent (AgentExecutor + CallbackHandler)
 │         │    ├── generation: tool-calling LLM steps
 │         │    └── tool span(s): mass_edit / schedule_shift / plan_analysis / macros / user_max / coach_* / recommender
 │         ├── span: tool_result_dispatcher (incl. nested simple_chat_generator if analytical summary)
 │         └── fallback generation: simple_chat_generator (if not handled by tools)
 ├── Event mass_edit_apply / schedule_shift_apply -> span: direct_apply (HTTP to workouts-service)

[WebSocket /chat/simple] 1 сообщение = 1 Trace (grouped by session_id)
 └── span: simple_chat_ws.message -> simple_chat_generator (CallbackHandler)

[HTTP POST /training-plans/* & /agent/*]
 └── HTTP request span (enqueue_task injects traceparent into Celery headers)
      └── [Async in agent-celery-worker, SAME trace_id]
           ├── plan_tasks: staged plan_generation (rpe_table, exercises, outline, skeleton, headers, sets, reconcile, summary/rationale, persist_db, notify_plans, notify_rpe)
           └── mass_edit_tasks: direct / agent mass edit / schedule shift

[HTTP POST /avatars/generate]
 └── span: avatars.generate -> observation(as_type="generation", model=model_id) around HuggingFace httpx POST
```

Ключевые технические детали по каждому пути:
1. **Единая точка подключения LangChain-колбэков**:
   - `llm_wrapper.generate_structured_output` (`ainvoke`) — центральное место для `mass_edit`, `plan_analysis`, `macros_manager`, `calendar_plans_recommender` и `plan_generation._genai_generate_json`. Добавление `CallbackHandler` в `config={"callbacks": [handler]}` и обёртки вокруг парсинга JSON / `_validate_against_schema` сразу покрывает все structured-output вызовы, фиксируя как LLM-токены, так и ошибки невалидного JSON от модели!
   - `simple_chat.SimpleChatSession.respond` (`ainvoke`) — добавляет `CallbackHandler` в `config`.
   - `tool_agent.run_tools_agent` (`AgentExecutor.ainvoke`) — добавляет `CallbackHandler` в `config` исполнителя; `AgentExecutor` автоматически создаст вложенные спаны агента, LLM-шагов и `lc_tool`-вызовов.
   - `conversation_graph.AutonomyManager` — использует синхронный `self.llm.invoke(...)`; передача `config={"callbacks": [handler]}` работает синхронно в том же активном OTel-спане.
2. **Семантика атрибутов (`propagate_attributes`)**:
   - На корневом наблюдении каждого сообщения/запроса устанавливаются:
     - `user_id`: исходный или псевдонимизированный `uid` (по выбранной политике);
     - `session_id`: WebSocket `session_id` (или `celery_task_id` как fallback вне WS);
     - `tags`: среда (`APP_ENV`), транспорт (`ws_chat`, `ws_simple`, `http_celery`, `http_sync`), экран (`screen`), режим (`plain`, `tool_agent`, `fsm`, `mass_edit`, `staged_plan`, `avatar`);
     - `metadata`: `correlation_id` (из `asgi-correlation-id` для стыковки с `structlog` и Sentry), `screen`, `applied_plan_id`, `calendar_plan_id`, `llm_provider`, `llm_model`, `celery_task_id`, `celery_queue`.
3. **Сквозная трассировка Celery + `_run_async` (EVENT, COMPAT)**:
   - При постановке задачи (`enqueue_task` или `.delay()` в `MassEditActiveHandler` / `MassEditFlexHandler` / роутерах): извлекается текущий W3C контекст через `TraceContextTextMapPropagator().inject(carrier)` и передаётся в **заголовках Celery-сообщения** (`apply_async(..., headers={"otel_carrier": carrier})` или `before_task_publish` сигнал Celery).
   - Почему **Celery headers + сигнал `task_prerun`/`task_postrun`** вместо изменения позиционных/именованных аргументов каждой задачи:
     1) **COMPAT**: существующие сигнатуры `@shared_task` (`generate_plan_task(user_data, user_id)`, `execute_applied_mass_edit_task(...)`), прямые вызовы и моки в `tests/test_agent_service.py` не ломаются; старые сообщения в очереди без заголовка `otel_carrier` обрабатываются штатно, открывая новую корневую трассу.
     2) Централизованный lifecycle в `agent_service/celery_app.py` (через сигналы `before_task_publish`, `task_prerun`, `task_postrun`, `task_failure`): автоматически подключает parent OTel context, создаёт корневой спан задачи, привязывает `user_id`/`task_id`/`queue`, а в `task_postrun` вызывает `trace.detach(token)` и `langfuse.flush()` с ограничением времени (`LANGFUSE_FLUSH_TIMEOUT_SECONDS`).
   - В `plan_tasks.py._run_async`: если вызывается `ThreadPoolExecutor` fallback (когда event loop уже запущен), контекст `contextvars.copy_context()` передаётся в `executor.submit(ctx.run, asyncio.run, coro)`, чтобы дочерние спаны `plan_generation.py` не оторвались от родительского спана Celery-задачи.
4. **Подсчёт токенов и стоимости (`DATA`)**:
   - Для `gemini-2.5-flash-lite` (и моделей Fireworks) `langchain-google-genai` / `langchain-openai` передают `usage_metadata` (`input_tokens`, `output_tokens`, `total_tokens`) через `CallbackHandler`. В случае расхождений или нулевой стоимости для новых имён моделей Gemini в проекте Langfuse настраивается таблица моделей (`Settings > Models`) с паттерном сопоставления имён.
   - Для `plan_generation.py`: при использовании rate-limiter (`_acquire_genai_rate_limit`) фиксируется отдельный span/атрибут времени ожидания квоты (`rate_limit_wait_ms`) и число ретраев, чтобы отличать задержку самого LLM от локального троттлинга.
   - Для `avatars.py`: `start_as_current_observation(as_type="generation", name="hf_avatar_generate", model=model_id)` фиксирует промпт (с учётом `mask`), модель, HTTP-статус и размер сгенерированного изображения без сохранения бинарных байтов картинки в трассу.

### 3. Анализ шести семейств контрактов

- **READY** ([DEC-20261112-capability-readiness-contract.md](../../../../docs/decisions/DEC-20261112-capability-readiness-contract.md)):
  - Зависимости стека наблюдаемости: `langfuse-web`, `langfuse-worker`, `postgres-langfuse`, `clickhouse-langfuse` (`24.8` LTS, БД `langfuse`), `redis-langfuse` (`noeviction`), `rustfs`/S3.
  - Явные режимы для `agent-service`: `disabled` (флаг выключен или ключи не заданы), `degraded` (ошибки экспорта/таймаут), `ready` (клиент активен и `auth_check()`/экспорт работают).
  - Отказ Langfuse не делает недоступным ни один пользовательский сценарий (`/chat/ws`, `/chat/simple`, генерация планов, массовая правка, аватары); независимые функции работают без профилей `analytics` / `observability`.
- **EVENT** ([DEC-20261112-event-delivery-contract.md](../../../../docs/decisions/DEC-20261112-event-delivery-contract.md)):
  - Асинхронная буферизация OTel-батчей; для Celery-воркеров явный `flush()` в `task_postrun`; в Langfuse `web -> RustFS/S3 + Redis BullMQ (noeviction) -> worker -> ClickHouse`. При перезапуске или временной недоступности `langfuse-web` SDK сбрасывает переполненный буфер локально (fail-open), не блокируя память воркера.
- **DATA** ([DEC-20261112-data-semantics-contract.md](../../../../docs/decisions/DEC-20261112-data-semantics-contract.md)):
  - Чёткое разделение сущностей: `trace_id` = одно пользовательское сообщение / одна задача, `session_id` = WebSocket-сессия диалога, `correlation_id` = сквозной идентификатор запроса в логах и Sentry. Данные телеметрии (`langfuse.*`) изолированы от доменных CDC-витрин (`raw.*`, `analytics.*`).
- **ACCESS** ([DEC-20261112-access-contract.md](../../../../docs/decisions/DEC-20261112-access-contract.md)):
  - Инициатор (`user_id` из проверенного Firebase JWT или `X-User-Id`) и сценарий `coach_athlete_plan` (тренер смотрит/правит план `athlete_id`) явно различаются в метаданных без расширения прав. Секреты (`FIREBASE_*`, `GEMINI_API_KEY`, `HF_TOKEN`, `INTERNAL_GATEWAY_SECRET`, JWT) вырезаются функцией `mask`. Доступ к UI Langfuse и ClickHouse защищён аутентификацией и не открывается в публичный API `gateway`.
- **COMPAT** ([DEC-20261112-contract-compatibility.md](../../../../docs/decisions/DEC-20261112-contract-compatibility.md)):
  - Передача контекста в Celery через заголовки/опциональный носитель сохраняет 100% обратную совместимость с существующими задачами и тестами (`test_agent_service.py`).
  - Обновление ClickHouse `24.1 -> 24.8` требует предварительной проверки `system.warnings` и replay существующих CDC-таблиц `raw.*` (Kafka Engine + `ReplacingMergeTree`).
- **EXEC** ([DEC-20261112-operation-execution-contract.md](../../../../docs/decisions/DEC-20261112-operation-execution-contract.md)):
  - Сбой инструмента, ошибка парсинга structured JSON или отказ доменного сервиса фиксируется в соответствующем observation с `level="ERROR"` и описанием причины; сбой самой телеметрии не меняет статус бизнес-операции.

## Risks / Trade-offs

- **Производительность и память на одном сервере (Coolify/Hetzner):** полный стек Langfuse v3 (Web + Worker + Postgres + Redis + MinIO + ClickHouse) потребляет значительную RAM (официальная рекомендация от 16 GiB для полной нагрузки; для малого трафика с лимитами контейнеров — порядка 2–4 GiB сверх основного стека). *Смягчение:* вынести в отдельный compose-профиль `observability`, а в `docker-compose.prod.yml` добавлять только после подтверждения бюджета памяти или на отдельный узел/управляемый ClickHouse+S3.
- **Риски обновления ClickHouse `24.1 -> 24.8` для CDC-контура:** изменение поведения `Kafka` engine пула консюмеров между `24.1` и `24.8`. *Смягчение:* либо выбрать Вариант B (отдельный `clickhouse-langfuse:24.8`), либо перед обновлением общего инстанса проверить `system.warnings`, consumer lag (`system.kafka_consumers`) и replay всех 7 Debezium-коннекторов.
- **Синхронные вызовы внутри `ConversationGraph.AutonomyManager` и `_run_async` с `ThreadPoolExecutor`:** риск разрыва OTel-контекста. *Смягчение:* явный перенос `contextvars.copy_context()` в `_run_async` и интеграционные тесты сквозной трассировки.
- **Потеря стоимости токенов для новых имён моделей Gemini (`gemini-2.5-flash-lite`) или Fireworks:** Langfuse может показывать `cost = 0`, если модель не найдена в реестре цен. *Смягчение:* прописать model pricing mapping в настройках проекта Langfuse и проверить в задаче верификации.
- **Влияние на существующие тесты (`OBS-10` из `system-map.md`):** `test_agent_service.py` импортирует `app` и `engine` при старте; если `observability` попытается дернуть сеть при импорте, тесты станут нестабильными. *Смягчение:* `LANGFUSE_ENABLED=false` по умолчанию и ленивая/безопасная инициализация клиента без сетевых вызовов при импорте.

## Migration / Rollout Plan

1. **Инфраструктурная подготовка (этап 1):** добавить профиль `observability` в `docker-compose.yml` (`langfuse-web`, `langfuse-worker`, `postgres-langfuse`, `redis-langfuse` с `noeviction`, `rustfs` + init bucket `langfuse`, `clickhouse-langfuse:24.8`) и шаблон переменных в `.env.example`, проверить миграции Langfuse Web/Worker и сохранность CDC (`raw.*` / `analytics.*`).
2. **SDK и центральный слой `agent-service` (этап 2):** добавить актуальную версию `langfuse` (`>=3.0`, целевой latest SDK совместимый с Python 3.12 и OTel) в `services/agent-service/pyproject.toml`, реализовать `agent_service/observability.py` с fail-open, `mask`, `propagate_attributes`, `start_as_current_observation` (используя `as_type="agent"`, `"tool"`, `"generation"`, `"retriever"`, `"chain"`, `"span"`) и `CallbackHandler`.
3. **Инструментирование workflow (этап 3):**
   - `llm_wrapper.py`, `simple_chat.py`, `tool_agent.py`, `conversation_graph.py`;
   - `event_dispatcher.py`, `message_handlers.py`, `tool_result_dispatcher.py`, `main.py` (`/chat/ws`, `/chat/simple`), `routers/avatars.py`;
   - `celery_app.py` (сигналы propagate + flush) и `_run_async` в `plan_tasks.py` + `plan_generation.py`.
4. **Верификация и запуск (этап 4):** unit/integration тесты с in-memory OTel `SpanExporter` (без необходимости живого Langfuse в unit-тестах) + сквозной прогон в Docker Compose (`observability`) с проверкой реальных трасс в Langfuse UI и ClickHouse (`langfuse.*`), а также проверка fail-open при остановленном `langfuse-web`.
5. **Откат:** отключение через `LANGFUSE_ENABLED=false` (без миграций БД `agent-service` и без изменения контрактов клиентов).
