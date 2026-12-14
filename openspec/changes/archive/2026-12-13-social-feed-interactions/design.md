# Design: Social Feed Post Mutations (Backend)

## 1. Routes & Schemas (`social-service/posts.py`)
- Add `PostUpdate(BaseModel)`:
  - `content: str | None = None` (if provided: trimmed non-empty, `<= 5000` chars)
  - `scope: str | None = None` (if provided: one of `{"public", "followers", "private"}`)
  - Validate that at least one of `content` or `scope` is provided (`422` otherwise).
- `@router.patch("/{post_id}", response_model=PostResponse)`:
  - Validates `UUID(post_id)` (`400` on invalid UUID).
  - Fetches `Post` where `Post.id == post_uuid` and `Post.deleted_at.is_(None)` (`404` if missing).
  - Ownership check: `post.firebase_uid == raw_user_id` OR `post.user_id == firebase_uid_to_uuid(raw_user_id)` (checking `raw_user_id` from `X-User-Id` consistently with `create_post`); raises `403` if mismatched.
  - Updates `content` / `scope` / `updated_at = datetime.utcnow()`, records `OutboxEvent` (`app.social.post.updated` / `social.post.updated`), commits, returns `PostResponse`.
- `@router.delete("/{post_id}")`:
  - Validates `UUID(post_id)` (`400`), fetches non-deleted `Post` (`404`), checks ownership (`403`).
  - Sets `post.deleted_at = datetime.utcnow()`, records `OutboxEvent` (`app.social.post.deleted` / `social.post.deleted`), commits, returns `{"deleted": True, "id": str(post.id)}`.

## 2. Gateway Compatibility
- `gateway/gateway_app/routes/social.py` already proxies `GET`, `POST`, `PUT`, `DELETE`, `PATCH` on `/api/v1/social/{path:path}` to `social-service:8001/social/{path}`, forwarding authenticated `X-User-Id`. No gateway change is required.
