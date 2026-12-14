# Proposal: Messenger Inbox Metadata, Read Receipts & Push Token Registration (Backend)

## Why

В `messaging-service` уже работают `GET /messaging/channels`, пагинация `GET /messaging/channels/{id}/messages?before=...` и `POST /messaging/messages/{id}/ack`, но для полноценного мессенджера в клиенте не хватает:
1. Превью последнего сообщения (`last_message`) и счётчика непрочитанных (`unread_count`) в списке каналов `GET /messaging/channels` (с сортировкой по активности).
2. Контракта регистрации push-токенов устройств (`POST /messaging/push-tokens`, `DELETE /messaging/push-tokens/{token}`) с привязкой к доверенному `X-User-Id` (`ACCESS`).

## What Changes

- **Обогащение `GET /messaging/channels` (`messaging-service/channels.py`):**
  - В `ChannelResponse` добавить обратно совместимые опциональные поля `last_message: dict | None = None` (`id`, `sender_id`, `content`, `created_at`) и `unread_count: int = 0` (количество сообщений других участников канала без `MessageAcknowledgment(status='read')` от текущего пользователя).
  - Сортировать каналы по `Channel.updated_at DESC, Channel.id ASC` (и обновлять `channel.updated_at` при отправке сообщения в `messages.py` / `websocket_handler.py`).
- **Регистрация push-токенов (`messaging-service/models.py`, `messaging-service/device_tokens.py`, `messaging-service/main.py`):**
  - Добавить модель `DevicePushToken` (`id`, `user_id: UUID`, `token: String(512)` unique per user, `platform: String(32)`, `updated_at`) и эндпоинты:
    - `POST /messaging/push-tokens` (идемпотентный upsert токена для текущего `X-User-Id`);
    - `GET /messaging/push-tokens` (список токенов текущего пользователя);
    - `DELETE /messaging/push-tokens/{token}` (удаление только собственного токена текущего пользователя — `ACCESS`).
  - *(Non-goal: фактическая отправка push-уведомлений в FCM/APNs требует production Firebase Admin / APNs ключей и остаётся отдельным инфраструктурным этапом.)*
- **Тесты (`messaging-service/tests/test_inbox_receipts_push.py`):**
  - Проверка `last_message` и `unread_count` в `GET /messaging/channels`, уменьшение `unread_count` до `0` после `POST /messaging/messages/{id}/ack` (`status: 'read'`), пагинация сообщений по `before`, и `ACCESS`-изоляция `push-tokens`.

## Capabilities

### New Capabilities
- `messenger-inbox-receipts-and-push`: обогащённый inbox каналов (`last_message`, `unread_count`), учёт read-ack и привязанная к пользователю регистрация push-токенов.

## Impact

- `messaging-service/{models,channels,messages,websocket_handler,device_tokens,main}.py`
- `messaging-service/tests/test_inbox_receipts_push.py`
- Применимые контракты: `ACCESS`, `COMPAT`, `EVENT`.
