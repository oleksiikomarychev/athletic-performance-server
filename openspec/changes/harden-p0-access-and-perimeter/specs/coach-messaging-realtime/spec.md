# coach-messaging-realtime Delta

## MODIFIED Requirements

### Requirement: Authenticated WebSocket connection with Firebase UID normalization
The `/messaging/ws` endpoint SHALL authenticate connections via a verified Firebase ID token (`?token=...`, checking `audience=FIREBASE_PROJECT_ID`, `aud`/`iss`, and failing closed when unset) or trusted internal headers (`X-Internal-Secret` + `X-User-Id`). Unauthenticated or foreign-project connections SHALL close with code `4401` when `WS_ALLOW_UNVERIFIED_USER_ID` is false (default), and authenticated UIDs SHALL be normalized via `firebase_uid_to_uuid()`.

#### Scenario: Reject unverified user_id query parameter by default
- **GIVEN** `WS_ALLOW_UNVERIFIED_USER_ID` is `false` (default)
- **WHEN** a client opens `/messaging/ws?user_id=firebase_uid_1` without a valid Firebase JWT token or valid `X-Internal-Secret`
- **THEN** the server closes the WebSocket connection with code `4401` without registering the connection

#### Scenario: Reject valid Firebase token from a foreign Firebase project
- **GIVEN** `FIREBASE_PROJECT_ID` is configured for this environment and `WS_ALLOW_UNVERIFIED_USER_ID` is `false`
- **WHEN** a client connects to `/messaging/ws?token=<foreign-project-firebase-jwt>` whose `aud`/`iss` belong to a different Firebase project
- **THEN** the server rejects the token and closes the WebSocket connection with code `4401` without registering the connection

#### Scenario: Fail closed when FIREBASE_PROJECT_ID is missing
- **GIVEN** `FIREBASE_PROJECT_ID` is unset or empty and `WS_ALLOW_UNVERIFIED_USER_ID` is `false`
- **WHEN** a client attempts to authenticate on `/messaging/ws?token=<firebase-jwt>`
- **THEN** the server refuses authentication and closes the WebSocket connection with code `4401`

#### Scenario: Authenticated Firebase UID joins channel and matches REST membership
- **GIVEN** a channel whose `ChannelMember` row stores `firebase_uid_to_uuid("firebase_athlete_1")`
- **WHEN** the client connects to `/messaging/ws?token=<valid-firebase-jwt>` resolving to `"firebase_athlete_1"` and sends `{"type": "join_channel", "channel_id": "<channel_uuid>"}`
- **THEN** the server normalizes the UID via `firebase_uid_to_uuid`, confirms membership, adds the socket to the channel room, and sends `{"type": "joined", "channel_id": "<channel_uuid>", "user_id": "<normalized_uuid>"}`

#### Scenario: Non-member cannot join or send messages to a channel
- **GIVEN** an authenticated user who is not an active member of `<channel_uuid>`
- **WHEN** the user sends `join_channel` or `send_message` for `<channel_uuid>` over `/messaging/ws`
- **THEN** the server responds with `{"type": "error", "code": "NOT_MEMBER", ...}` and does not persist or broadcast a message
