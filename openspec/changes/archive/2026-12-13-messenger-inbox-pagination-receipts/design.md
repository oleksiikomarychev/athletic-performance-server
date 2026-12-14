# Design: Messenger Inbox Metadata, Read Receipts & Push Tokens (Backend)

## 1. Inbox Metadata (`messaging-service/channels.py`)
- Add optional fields to `ChannelResponse`:
  - `last_message: dict | None = None` (`{"id", "sender_id", "content", "kind", "created_at"}`)
  - `unread_count: int = 0`
- For each channel in `list_channels`:
  - Fetch latest non-deleted `Message` (`order_by(Message.created_at.desc()).first()`).
  - Count non-deleted `Message` rows where `sender_id != current_user_uuid` and no `MessageAcknowledgment(message_id=Message.id, user_id=current_user_uuid, status='read')` exists.
- Update `channel.updated_at = datetime.utcnow()` when a message is persisted in `messages.py` and `websocket_handler.py`.

## 2. Device Push Tokens (`messaging-service/models.py`, `device_tokens.py`, `main.py`)
- Table `device_push_tokens`: `id: UUID PK`, `user_id: UUID index`, `token: String(512)`, `platform: String(32)` (`ios|android|web`), `updated_at: DateTime`, unique constraint `(user_id, token)`.
- Router `prefix="/messaging/push-tokens"`: `POST ""` (idempotent upsert), `GET ""` (caller's tokens), `DELETE "/{token}"` (caller's token only, `404` otherwise).
