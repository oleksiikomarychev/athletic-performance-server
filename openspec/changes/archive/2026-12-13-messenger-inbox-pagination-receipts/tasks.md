# Tasks: Messenger Inbox, Read Receipts & Push Tokens (Backend)

## 1. Inbox Metadata & Channel Activity Ordering
- [x] 1.1 Update `messaging-service/channels.py`: enrich `ChannelResponse` with `last_message` and `unread_count`, and order channels by recent activity while preserving cursor pagination compatibility.
- [x] 1.2 Update `messaging-service/messages.py` and `websocket_handler.py` to bump `channel.updated_at` on new message commit.

## 2. Push Token Registration
- [x] 2.1 Add `DevicePushToken` model to `messaging-service/models.py`, create `messaging-service/device_tokens.py` (`POST`/`GET`/`DELETE /messaging/push-tokens`), and include the router in `messaging-service/main.py`.

## 3. Verification & Evidence
- [x] 3.1 Create `messaging-service/tests/test_inbox_receipts_push.py` covering `last_message`, `unread_count` before/after read ack, message `before` pagination, and `push-tokens` ACCESS isolation.
- [x] 3.2 Run `PYTHONPATH=messaging-service .venv/bin/python -m pytest messaging-service/tests/ -v` and record actual verification results below.

## Verification Evidence

Command: `PYTHONPATH=messaging-service .venv/bin/python -m pytest messaging-service/tests/ -v` → `45 passed in 0.34s`.

| Requirement | Scenario | Check | Result | Limitations |
| --- | --- | --- | --- | --- |
| Channels inbox returns last message preview and per-user unread count | Inbox reports unread count and decrements to zero after read acknowledgment; channels sort by recent activity with cursor pagination and messages paginate via `before` | `messaging-service/tests/test_inbox_receipts_push.py` (`test_inbox_last_message_and_unread_count_decrement_after_read_ack`, `test_channels_ordered_by_recent_activity_and_cursor_pagination`, `test_messages_before_pagination`) + full `messaging-service/tests/` (45 passed) | Passed | In-memory SQLite test fixture (`conftest.py`) |
| Users can register and unregister device push tokens scoped to their principal | User registers/upserts push token and another user sees empty list and gets `404` on delete | `messaging-service/tests/test_inbox_receipts_push.py` (`test_push_tokens_upsert_and_access_isolation`) | Passed | External FCM/APNs dispatch requires production credentials (non-goal) |
