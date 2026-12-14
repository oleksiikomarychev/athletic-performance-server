# coach-messaging-realtime Specification

## Purpose

Defines authenticated WebSocket connection handling, deterministic Firebase UID normalization (`firebase_uid_to_uuid`), channel membership checks, and real-time message broadcasting (both WebSocket and REST-originated) in `messaging-service`.

## Requirements

### Requirement: Authenticated WebSocket connection with Firebase UID normalization
The messaging service WebSocket endpoint `/messaging/ws` SHALL authenticate incoming connections using a verified Firebase ID token (`?token=...`) or a trusted internal gateway header pair (`X-Internal-Secret` + `X-User-Id`), SHALL reject unauthenticated or unverified connections with close code `4401` when `WS_ALLOW_UNVERIFIED_USER_ID` is false (default), and SHALL normalize any authenticated Firebase UID or UUID through `firebase_uid_to_uuid()` consistently with REST endpoints.

#### Scenario: Reject unverified user_id query parameter by default
- **GIVEN** `WS_ALLOW_UNVERIFIED_USER_ID` is `false` (default)
- **WHEN** a client opens `/messaging/ws?user_id=firebase_uid_1` without a valid Firebase JWT token or valid `X-Internal-Secret`
- **THEN** the server closes the WebSocket connection with code `4401` without registering the connection

#### Scenario: Authenticated Firebase UID joins channel and matches REST membership
- **GIVEN** a channel whose `ChannelMember` row stores `firebase_uid_to_uuid("firebase_athlete_1")`
- **WHEN** the client connects to `/messaging/ws?token=<valid-firebase-jwt>` resolving to `"firebase_athlete_1"` and sends `{"type": "join_channel", "channel_id": "<channel_uuid>"}`
- **THEN** the server normalizes the UID via `firebase_uid_to_uuid`, confirms membership, adds the socket to the channel room, and sends `{"type": "joined", "channel_id": "<channel_uuid>", "user_id": "<normalized_uuid>"}`

#### Scenario: Non-member cannot join or send messages to a channel
- **GIVEN** an authenticated user who is not an active member of `<channel_uuid>`
- **WHEN** the user sends `join_channel` or `send_message` for `<channel_uuid>` over `/messaging/ws`
- **THEN** the server responds with `{"type": "error", "code": "NOT_MEMBER", ...}` and does not persist or broadcast a message

### Requirement: Real-time channel message broadcast from both WebSocket and REST sends
When a channel member sends a message via WebSocket `send_message` or via REST `POST /messaging/channels/{channel_id}/messages`, the messaging service SHALL persist the message to the database and broadcast a normalized `type: "message"` event (including `id`, `message_id`, `channel_id`, `sender_id`, `content`, `kind`, `created_at`, and `timestamp`) to all sockets joined to that channel room after commit.

#### Scenario: Message sent over WebSocket is persisted and broadcast to joined members
- **GIVEN** two channel members connected to `/messaging/ws` and joined to `<channel_uuid>`
- **WHEN** member A sends `{"type": "send_message", "channel_id": "<channel_uuid>", "content": "Ready for squat day", "kind": "text"}`
- **THEN** the message is committed in PostgreSQL/DB with `sender_id = firebase_uid_to_uuid(member_A_uid)`
- **AND** both member A and member B receive a `{"type": "message", ...}` frame containing `id`, `message_id`, `sender_id`, `content`, and `created_at`

#### Scenario: Message sent via REST POST is broadcast to connected WebSocket members
- **GIVEN** member B is connected to `/messaging/ws` and joined to `<channel_uuid>`
- **WHEN** member A sends a message via `POST /messaging/channels/<channel_uuid>/messages`
- **THEN** the REST endpoint commits the message, returns HTTP `201` with `MessageResponse`, and broadcasts a `{"type": "message", ...}` frame to member B over WebSocket
