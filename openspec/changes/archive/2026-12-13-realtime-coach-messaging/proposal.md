# Proposal: Real-time Coach Messaging WebSocket Auth, UID Normalization & Broadcast

## Why

В `messaging-service` уже существует WebSocket-обработчик `/messaging/ws` (`messaging-service/websocket_handler.py`), однако реальная доставка сообщений для клиентов (включая Flutter `CoachChatScreen`) не работает по трём конкретным причинам, установленным чтением кода:
1. **Несовместимость с Firebase UID (`COMPAT` / `DATA`):** REST-роуты (`channels.py`, `messages.py`) преобразуют `X-User-Id` через `firebase_uid_to_uuid()`, тогда как `websocket_handler.handle_websocket()` и `check_channel_membership()` вызывают `UUID(user_id)` напрямую. Любой пользователь с Firebase UID получает мгновенное закрытие сокета `4001: Unauthorized: invalid user_id format`.
2. **Отсутствие верификации токена (`ACCESS`):** `handle_websocket()` принимает произвольный query-параметр `?user_id=` или заголовок `X-User-Id` без проверки Firebase JWT или доверенного внутреннего секрета (это также отмечено как блокер prod-эксплуатации в `docs/architecture/system-map.md` и `nginx/templates/default.conf.template`).
3. **REST-отправка не рассылается по WebSocket (`EVENT`):** `POST /messaging/channels/{channel_id}/messages` (`messaging-service/messages.py`) сохраняет сообщение в БД и outbox, но не вызывает `manager.broadcast_to_channel(...)`, поэтому клиенты, подключённые к `/messaging/ws`, не получают сообщения, отправленные через REST fallback.

## What Changes

- **Аутентификация и нормализация идентификатора в `messaging-service/websocket_handler.py` и `messaging-service/config.py`:**
  - Верификация Firebase ID token из query-параметра `?token=` (по образцу `services/agent-service/agent_service/main.py` через `google.oauth2.id_token.verify_firebase_token` и `FIREBASE_PROJECT_ID`).
  - Поддержка доверенного внутреннего заголовка `X-Internal-Secret` + `X-User-Id` для service-to-service/gateway вызовов.
  - Явный opt-in флаг `WS_ALLOW_UNVERIFIED_USER_ID` (по умолчанию `false`): без него неподтверждённые `?user_id=` / `X-User-Id` отклоняются с кодом `4401`.
  - Нормализация `user_id` через `firebase_uid_to_uuid(raw_user_id)` в `handle_websocket`, `check_channel_membership` и `handle_send_message`.
  - Отправка подтверждения `{"type": "joined", "channel_id": ..., "user_id": ...}` подключившемуся сокету после успешного `join_channel`.
  - Единый формат события `type: "message"` (содержит `id`, `message_id`, `channel_id`, `sender_id`, `content`, `kind`, `created_at`, `timestamp`) для совместимости с REST-ответом `MessageResponse`.
  - Динамическое получение сессии БД `database.SessionLocal()` в `get_db_session()` для корректной изоляции тестов.
- **Broadcast при REST-отправке в `messaging-service/messages.py`:**
  - После успешного `db.commit()` в `POST /messaging/channels/{channel_id}/messages` выполнять best-effort рассылку события `type: "message"` участникам комнаты через `manager.broadcast_to_channel(...)`, не ломая REST-ответ при отсутствии активных сокетов.
- **Зависимости и конфигурация:**
  - Добавить `google-auth` в `messaging-service/requirements.txt`.
  - Пробросить `FIREBASE_PROJECT_ID` (и опциональный `INTERNAL_GATEWAY_SECRET` / `WS_ALLOW_UNVERIFIED_USER_ID`) в `messaging-service` в `docker-compose.yml`.
- **Автотесты:**
  - Добавить `messaging-service/tests/test_websocket.py` с проверками ACCESS (отклонение без токена/с невалидным токеном), нормализации Firebase UID, запрета `NOT_MEMBER`, доставки через WS `send_message` и broadcast из REST `POST /messages`.

## Capabilities

### New Capabilities
- `coach-messaging-realtime`: аутентификация `/messaging/ws`, нормализация Firebase UID, подписка на комнату канала и real-time рассылка сообщений (WS и REST → WS).

## Impact

- **Область влияния по карте возможностей (`docs/architecture/system-map.md`):** контуры `EVENTS / messaging`, `RUNTIME / nginx`, `CLIENT / Flutter` (`CoachChatScreen` и `MessagingService` в `../workoutapp_clients/flutter_app`).
- **Применимые принятые семейства контрактов:**
  - `ACCESS` (`docs/decisions/DEC-20261112-access-contract.md`): инициатор на `/messaging/ws` извлекается из проверенного Firebase JWT или доверенного `X-Internal-Secret`; подмена чужого `user_id` и доступ не-участника канала запрещены.
  - `COMPAT` (`docs/decisions/DEC-20261112-contract-compatibility.md`): формат WS-события обратно совместим с существующими полями (`message_id`, `timestamp`) и дополнен полями REST-контракта (`id`, `created_at`).
  - `EXEC` (`docs/decisions/DEC-20261112-operation-execution-contract.md`): WS-broadcast после REST-записи выполняется только после успешного `db.commit()`.
- **Связанные решения и edge cases:** `docs/decisions/DEC-20261112-access-contract.md`, `docs/decisions/DEC-20261112-contract-compatibility.md`, `docs/decisions/DEC-20261112-operation-execution-contract.md`. Отдельных edge-case файлов по `messaging-service` в `docs/edge-cases/` нет.
- **Согласованный объём vs открытые вопросы:**
  - Согласованный объём: выбор пользователя реализовать real-time WebSocket чат «тренер ↔ атлет» с именами отправителей и разделением своих/чужих сообщений.
  - Non-goals: мультиинстансный Redis pub/sub fanout между несколькими репликами `messaging-service`, push-уведомления FCM/APNs, общий inbox всех каналов, редактирование/удаление сообщений.
