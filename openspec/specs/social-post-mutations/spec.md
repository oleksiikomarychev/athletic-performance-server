# social-post-mutations Specification

## Purpose

Defines owner-restricted edit (`PATCH`) and soft-delete (`DELETE`) mutations for social feed posts in `social-service`, ensuring deleted posts are excluded from feed queries and non-owners receive `403 Forbidden`.

## Requirements

### Requirement: Post author can edit and soft-delete their own social posts
`social-service` SHALL expose `PATCH /social/posts/{post_id}` and `DELETE /social/posts/{post_id}` authenticated via `X-User-Id`, SHALL reject attempts by non-owners with HTTP `403 Forbidden`, SHALL return HTTP `404` for nonexistent or already-deleted posts, and SHALL exclude soft-deleted posts from feed queries.

#### Scenario: Author edits content and visibility scope of their own post
- **GIVEN** user A has created a social post `<post_id>`
- **WHEN** user A calls `PATCH /social/posts/<post_id>` with updated `content` and `scope`
- **THEN** the service updates the post, emits an outbox event, and returns HTTP `200` with the updated `PostResponse`

#### Scenario: Non-owner cannot edit or delete another user's post
- **GIVEN** user A owns `<post_id>`
- **WHEN** user B calls `PATCH /social/posts/<post_id>` or `DELETE /social/posts/<post_id>`
- **THEN** the service returns HTTP `403` and leaves the post unmodified

#### Scenario: Author soft-deletes their own post and it disappears from feed
- **GIVEN** user A owns `<post_id>`
- **WHEN** user A calls `DELETE /social/posts/<post_id>`
- **THEN** the service sets `deleted_at`, returns HTTP `200` with `{"deleted": true, "id": "<post_id>"}`
- **AND** subsequent `GET /social/posts` omits `<post_id>` and `GET /social/posts/<post_id>` or repeated `DELETE` returns HTTP `404`
