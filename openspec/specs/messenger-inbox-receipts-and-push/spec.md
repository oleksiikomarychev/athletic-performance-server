# messenger-inbox-receipts-and-push Specification

## Purpose

Defines inbox metadata (`last_message` preview and per-user `unread_count`), read acknowledgment decrementing, and principal-scoped device push token registration in `messaging-service`.

## Requirements

### Requirement: Channels inbox returns last message preview and per-user unread count
`GET /messaging/channels` SHALL return backward-compatible `last_message` preview and `unread_count` (count of non-deleted messages from other members lacking a `'read'` acknowledgment by the caller), and acknowledging messages via `POST /messaging/messages/{id}/ack` (`status: "read"`) SHALL decrement `unread_count` accordingly.

#### Scenario: Inbox reports unread count and decrements to zero after read acknowledgment
- **GIVEN** user A sends 2 messages to a direct channel with user B
- **WHEN** user B calls `GET /messaging/channels` before and after calling `POST /messaging/messages/{id}/ack` (`status: "read"`) on both messages
- **THEN** `GET /messaging/channels` initially returns `unread_count == 2` and `last_message.content` equal to the latest message
- **AND** after acknowledging both as `'read'`, `GET /messaging/channels` returns `unread_count == 0`

### Requirement: Users can register and unregister device push tokens scoped to their principal
`messaging-service` SHALL expose `POST /messaging/push-tokens`, `GET /messaging/push-tokens`, and `DELETE /messaging/push-tokens/{token}` scoped strictly to the authenticated `X-User-Id` principal.

#### Scenario: User registers push token and another user cannot read or delete it
- **GIVEN** user A registers token `"fcm-token-abc"` via `POST /messaging/push-tokens`
- **WHEN** user B lists `GET /messaging/push-tokens` or calls `DELETE /messaging/push-tokens/fcm-token-abc`
- **THEN** user B sees an empty list and gets `404` on delete, while user A sees and can delete their own token
