# Proposal

## Why

В текущем пайплайне коучинга (`crm-service` + `messaging-service` + `gateway`) отсутствует машина состояний и ролевая проверка переходов `CoachAthleteLink`: атлет может сам перевести `pending → active`, тренер может односторонне создать `active`-связь без согласия атлета, а жёсткий `UniqueConstraint("coach_id", "athlete_id")` блокирует повторный найм после `ended`. Одновременно `analytics_service` раскрывает тренировочную аналитику по неактивным и неоплаченным связям, биллинг привязан к разовому Stripe Checkout без абстракции под возможный переход на IAP, `messaging-service` создаёт дублирующийся direct-чат при активации связи, а `crm-service` имеет запрещённый in-memory SQLite fallback.

## What Changes

- Вводится строгая ролевая машина состояний `CoachAthleteLink`: `pending → accepted → active → ended`, а также терминальные исходы `declined`, `cancelled`, `expired`.
- **BREAKING** Удаляется одностороннее создание `active`-связи тренером (`POST /crm/relationships/` с `athlete_id`): инициатором связи всегда выступает атлет.
- **BREAKING** Удаляется статус `paused` из `CoachAthleteStatus`; при отмене автопродления подписка дорабатывает оплаченный месяц в статусе `active` (`canceled_at_period_end`) и затем переходит в `ended`.
- **BREAKING** Запрещается ручной перевод связи в статус `active` через `PATCH /crm/relationships/{link_id}/status`: переход `accepted → active` выполняет только платёжно-агностичный контур подписок после подтверждения оплаты.
- Вводится БД-инвариант кардинальности `1:N` (`UNIQUE (athlete_id) WHERE status IN ('pending', 'accepted', 'active')`): у атлета одновременно не более одного открытого запроса или одного активного тренера, без лимита учеников у тренера, с возможностью повторно нанять тренера после завершения прежней связи.
- Вводится платёжно-агностичная доменная сущность `CoachingEntitlement` для месячных подписок в `USD` и адаптерный контракт обработки событий провайдера (Stripe на первом этапе, переносимость на Apple App Store / Google Play IAP без изменения доменной модели CRM).
- В `messaging-service` вводится идемпотентное получение/создание (`get-or-create`) единого direct-канала по паре участников: атлет свободно общается с тренером до запроса, а при активации связи используется тот же канал без дублирования.
- Приводится в соответствие с `ACCESS` доступ тренера к данным атлета в `coach_planning_service` и `analytics_service` (включая AI-инструменты `coach_athlete_analysis` и `coach_portfolio_analysis`): чтение и редактирование тренировок/упражнений (без назначения нового календарного плана) разрешены только при `active` + действующем `CoachingEntitlement` и отзываются сразу при `ended` или истечении оплаты.
- Удаляется in-memory SQLite fallback в `crm-service` в соответствии с принятым требованием PostgreSQL.

### Границы и non-goals

- Вне scope этого change (вынесены в отдельные changes по [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md)):
  - витрина, поиск/фасеты, порог `PlanAdopter` и публичная проекция профиля (`coach-marketplace-discovery`);
  - публичный read-only просмотр тренировок/активного плана с настройкой приватности (`public-training-visibility`);
  - отзывы и синхронизация агрегатов рейтинга (`coach-reputation-and-reviews`);
  - реализация конкретного StoreKit / Google Play Billing SDK и серверной валидации чеков сторов (в этом change создаётся универсальный доменный контракт `CoachingEntitlement`, а текущая интеграция Stripe переводится на роль адаптера).

## Capabilities

### New Capabilities

- `coaching-relationships`: жизненный цикл связи тренер–спортсмен, кардинальность `1:N`, идемпотентный единый direct-чат и ролевая матрица прав доступа тренера к данным и правкам тренировок атлета.
- `coaching-entitlements`: платёжно-агностичная модель месячной подписки на коучинг, идемпотентная обработка событий оплаты/продления/отзыва и связь статуса подписки с активацией и завершением коучинга.

### Modified Capabilities

Нет.

## Impact

- **Область карты возможностей ([system-map.md](../../../docs/architecture/system-map.md)):** `COACHING / CRM`, `EVENTS / messaging`, `AI` (инструменты тренера), `CLIENT` (Flutter).
- **Затронутые сервисы и границы:**
  - `crm-service`: модели/миграции (`coach_athlete_links`, новая таблица `coaching_entitlements`, миграция legacy `paused`), роутеры/сервисы `relationships`, `billing`, `coach_planning`, `analytics`, `internal_purge`, `database.py`/`config.py`.
  - `messaging-service`: `POST /messaging/channels` — идемпотентный `get-or-create` direct-канала по паре пользователей.
  - `gateway`: прокси `/api/v1/crm/*` и `/api/v1/messaging/*` (проверка сквозных сценариев).
  - Прямые потребители: `agent-service` (`analyze_athlete_history`, `analyze_coach_athletes_portfolio`), Flutter-клиент (экран связи/оплаты/статусов; потребует согласованного обновления под новый статус `accepted` и удаление `paused`).
- **Связанные решения и edge cases:**
  - Согласованные правила: [DEC-20261212-coach-marketplace-model](../../../docs/decisions/DEC-20261212-coach-marketplace-model.md), [ACCESS](../../../docs/decisions/DEC-20261112-access-contract.md), [EXEC](../../../docs/decisions/DEC-20261112-operation-execution-contract.md), [DATA](../../../docs/decisions/DEC-20261112-data-semantics-contract.md), [EVENT](../../../docs/decisions/DEC-20261112-event-delivery-contract.md), [READY](../../../docs/decisions/DEC-20261112-capability-readiness-contract.md), [COMPAT](../../../docs/decisions/DEC-20261112-contract-compatibility.md), [PostgreSQL без SQLite fallback](../../../docs/decisions/DEC-20261112-postgresql-without-sqlite-fallback.md).
  - Существующих записей в `docs/edge-cases/` по `crm-service` / `messaging-service` нет.
- **Применимость шести семейств контрактов:**
  - `ACCESS`: применимо — ролевые переходы статусов, запрет одностороннего добавления, строгая проверка `active` + действующего `CoachingEntitlement` в `coach_planning`, `analytics` и AI-инструментах.
  - `EXEC`: применимо — атомарная активация `entitlement + link`, явная политика частичного сбоя при привязке direct-чата и проверке `accounts-service`.
  - `DATA`: применимо — единица/валюта цены (`amount_minor` в `USD`), чёткие состояния и временные границы периодов подписки, источник истины `CoachingEntitlement`.
  - `EVENT`: применимо — идемпотентная обработка повторных и переупорядоченных webhook/событий провайдера оплаты (оплата, продление, отмена, возврат/dispute).
  - `READY`: применимо — отказ от SQLite fallback в `crm-service`, явные коды ошибок при недоступности `accounts-service` / платёжного провайдера / `messaging-service`.
  - `COMPAT`: применимо — breaking-изменения статусов и инициатора связи требуют миграции существующих записей и координации с Flutter-клиентом.
- **Нерешённые/уточняемые технические параметры (зафиксированы как default-значения в `design.md`):** конкретные TTL для автоматического `expired` (`pending`: 7 дней, `accepted`: 72 часа) и длительность `grace_period` при сбое автопродления (3 дня) вынесены в конфигурацию `crm-service`.
