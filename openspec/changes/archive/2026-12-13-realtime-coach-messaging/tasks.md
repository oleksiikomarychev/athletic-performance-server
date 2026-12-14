# Tasks: Real-time Coach Messaging (Backend)

## 1. Configuration & Dependencies
- [x] 1.1 Update `messaging-service/config.py`: add `firebase_project_id`, `internal_gateway_secret`, and `ws_allow_unverified_user_id: bool = False`.
- [x] 1.2 Add `google-auth>=2.23.0` to `messaging-service/requirements.txt` and pass `FIREBASE_PROJECT_ID` / `INTERNAL_GATEWAY_SECRET` to `messaging-service` in `docker-compose.yml`.

## 2. WebSocket Auth, UID Normalization & Broadcast
- [x] 2.1 Update `messaging-service/websocket_handler.py`:
  - dynamically invoke `database.SessionLocal()` in `get_db_session()`;
  - add Firebase JWT verification (`_verify_firebase_token`) + trusted `X-Internal-Secret` check + default-deny `4401` for unverified `user_id`;
  - normalize `user_id` via `firebase_uid_to_uuid()` in `handle_websocket`, `check_channel_membership`, and `handle_send_message`;
  - send `{"type": "joined", "channel_id": channel_id, "user_id": user_id}` acknowledgment in `handle_join_channel`;
  - emit unified `type: "message"` payload (`id`, `message_id`, `channel_id`, `sender_id`, `content`, `kind`, `created_at`, `timestamp`) and expose `broadcast_channel_message(message)`.
- [x] 2.2 Update `messaging-service/messages.py`: after `db.commit()` / `db.refresh(message)` in `send_message`, invoke best-effort `await broadcast_channel_message(message)`.

## 3. Verification & Evidence
- [x] 3.1 Create `messaging-service/tests/test_websocket.py` testing:
  - unverified `?user_id=` rejected with `4401` by default;
  - invalid `?token=` rejected with `4401`;
  - valid Firebase JWT (mocked verifier) with non-UUID Firebase UID normalizes via `firebase_uid_to_uuid`, joins channel, receives `joined` ack;
  - trusted `X-Internal-Secret` + `X-User-Id` authenticates and normalizes Firebase UID;
  - non-member receives `NOT_MEMBER` on `join_channel` and `send_message`;
  - WS `send_message` commits and broadcasts to joined members;
  - REST `POST /messaging/channels/{id}/messages` commits and broadcasts over WS to joined members.
- [x] 3.2 Run messaging-service pytest suite (`PYTHONPATH=messaging-service .venv/bin/python -m pytest messaging-service/tests/test_websocket.py messaging-service/tests/test_messages_api.py messaging-service/tests/test_channels_api.py -v` -> `19 passed in 0.18s`) and `openspec validate --all --strict --no-interactive` (`16 passed, 0 failed`).
- [x] 3.3 Record requirement-to-evidence verification results and limitations below.

## Verification Evidence

| Requirement | Scenario | Check | Result | Limitations |
| --- | --- | --- | --- | --- |
| Authenticated WebSocket connection with Firebase UID normalization | Reject unverified user_id query parameter by default | `messaging-service/tests/test_websocket.py::test_ws_rejects_unverified_user_id_by_default`, `test_ws_rejects_invalid_token_with_4401` | PASSED | Verified via FastAPI `TestClient` |
| Authenticated WebSocket connection with Firebase UID normalization | Authenticated Firebase UID joins channel and matches REST membership | `messaging-service/tests/test_websocket.py::test_ws_authenticated_firebase_uid_normalizes_and_joins_channel`, `test_ws_trusted_internal_gateway_secret_authenticates_and_normalizes` | PASSED | Firebase token verifier mocked (`_verify_firebase_token`); live Google JWKS verification not exercised in offline unit tests |
| Authenticated WebSocket connection with Firebase UID normalization | Non-member cannot join or send messages to a channel | `messaging-service/tests/test_websocket.py::test_ws_non_member_cannot_join_or_send_message` | PASSED | In-memory SQLite test fixture |
| Real-time channel message broadcast from both WebSocket and REST sends | Message sent over WebSocket is persisted and broadcast to joined members | `messaging-service/tests/test_websocket.py::test_ws_send_message_commits_and_broadcasts_to_joined_members` | PASSED | In-memory SQLite test fixture; Redis presence stubbed |
| Real-time channel message broadcast from both WebSocket and REST sends | Message sent via REST POST is broadcast to connected WebSocket members | `messaging-service/tests/test_websocket.py::test_rest_post_message_commits_and_broadcasts_to_ws_members` | PASSED | Single-process `ConnectionManager` (multi-replica pub/sub fanout out of scope) |
