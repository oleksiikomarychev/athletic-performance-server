# Design: Real-time Coach Messaging WebSocket Auth, UID Normalization & Broadcast

## Context & Boundaries
- **Service:** `messaging-service/` (`main.py`, `config.py`, `websocket_handler.py`, `messages.py`, `utils.py`, `requirements.txt`).
- **Edge & Compose:** `nginx/templates/default.conf.template` already proxies `/messaging/ws` to `messaging-service:8002`; `docker-compose.yml` configures env vars for `messaging-service`.
- **Consumer:** Flutter client `workoutapp_clients/flutter_app` (`MessagingService`, `CoachChatScreen`) in paired change `realtime-coach-messaging`.

## Key Decisions

### 1. ACCESS: WebSocket Authentication (`websocket_handler.py`, `config.py`)
Add settings to `messaging-service/config.py`:
- `firebase_project_id: str | None = None` (reads `FIREBASE_PROJECT_ID`)
- `internal_gateway_secret: str | None = None` (reads `INTERNAL_GATEWAY_SECRET`)
- `ws_allow_unverified_user_id: bool = False` (reads `WS_ALLOW_UNVERIFIED_USER_ID`)

Token verification helper `_verify_firebase_token(token: str) -> str | None`:
- Uses `google.oauth2.id_token.verify_firebase_token` + `google.auth.transport.requests.Request()` inside `asyncio.to_thread(...)` (identical pattern to `services/agent-service/agent_service/main.py`).
- Checks `firebase.project_id == settings.firebase_project_id` when `firebase_project_id` is configured.
- Returns `claims.get("uid") or claims.get("sub")`.
- Fails closed (`None`) if `google-auth` is unavailable or token verification raises.

Connection authentication order in `handle_websocket(websocket)`:
1. Check `token = websocket.query_params.get("token")` → verify via `_verify_firebase_token(token)`. If `token` was provided and invalid, close with `4401`.
2. Else check `x_internal_secret = websocket.headers.get("x-internal-secret")` and `x_user_id = websocket.headers.get("x-user-id")` → if `settings.internal_gateway_secret` is non-empty and `hmac.compare_digest(x_internal_secret, settings.internal_gateway_secret)` and `x_user_id` is non-empty, trust `x_user_id`.
3. Else if `settings.ws_allow_unverified_user_id` is `True`, accept `user_id` query param or `x-user-id` header (explicit local dev escape hatch only).
4. Otherwise close with code `4401` (`Unauthorized`).

### 2. DATA & COMPAT: Firebase UID Normalization
- Convert authenticated `raw_user_id` via `user_uuid = firebase_uid_to_uuid(raw_user_id)` and `user_uuid_str = str(user_uuid)`.
- Use `user_uuid` for `ChannelMember.user_id` lookup in `check_channel_membership`, `Message.sender_id` creation, and `ConnectionManager` registration (`user_uuid_str`).
- Use `database.SessionLocal()` inside `get_db_session()` so test monkeypatching of `database.SessionLocal` applies cleanly to WebSocket handlers.

### 3. EVENT & COMPAT: Unified Message Event Payload & REST → WS Broadcast
- Helper `build_ws_message_payload(message: Message) -> dict`:
  ```python
  created_iso = message.created_at.isoformat()
  return {
      "type": "message",
      "id": str(message.id),
      "message_id": str(message.id),
      "channel_id": str(message.channel_id),
      "sender_id": str(message.sender_id),
      "content": message.content,
      "kind": message.kind,
      "created_at": created_iso,
      "timestamp": created_iso,
  }
  ```
- `handle_join_channel`: after `manager.join_channel(websocket, channel_id)`, send `{"type": "joined", "channel_id": channel_id, "user_id": user_id}` directly to `websocket`, then broadcast `user_joined` to others.
- `messages.py` `send_message`: after `db.commit()` and `db.refresh(message)`, call `await broadcast_channel_message(message)` wrapped in `try/except` so best-effort WS broadcast never causes a committed REST message to return 500.

## Compatibility & Rollout
- Backward compatible with existing REST callers (`MessageResponse` unchanged) and existing WS payload fields (`message_id`, `timestamp` preserved alongside `id`, `created_at`).
- Because `WS_ALLOW_UNVERIFIED_USER_ID` defaults to `false`, any client connecting to `/messaging/ws` must pass `?token=<firebase-id-token>` (implemented in the paired Flutter change) or trusted `X-Internal-Secret` + `X-User-Id`.
