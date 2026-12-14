# Tasks: Social Feed Post Mutations (Backend)

## 1. Implement Owner Edit & Soft-Delete Endpoints
- [x] 1.1 Update `social-service/posts.py`: add `PostUpdate` schema, `PATCH /social/posts/{post_id}`, and `DELETE /social/posts/{post_id}` with owner verification (`403`), missing/deleted handling (`404`), and outbox event creation.

## 2. Verification & Evidence
- [x] 2.1 Create `social-service/test_post_mutations.py` testing owner `PATCH`, owner `DELETE`, non-owner `403` rejection on both, removal of soft-deleted post from `GET /social/posts`, and `404` on second delete / missing post.
- [x] 2.2 Run `PYTHONPATH=social-service .venv/bin/python -m pytest social-service/test_post_mutations.py social-service/test_posts_api.py social-service/test_comments_reactions.py social-service/test_feed.py social-service/test_subscriptions.py -v` and `openspec validate --all --strict --no-interactive`.
- [x] 2.3 Fill in the verification evidence table below with actual commands, results, and limitations.

## Verification Evidence

| Requirement | Scenario | Check | Result | Limitations |
| --- | --- | --- | --- | --- |
| Post author can edit and soft-delete their own social posts | Author edits content and visibility scope of their own post | `PYTHONPATH=social-service .venv/bin/python -m pytest social-service/test_post_mutations.py social-service/test_posts_api.py social-service/test_comments_reactions.py social-service/test_feed.py social-service/test_subscriptions.py -v` (`test_owner_can_patch_content_and_scope`, `test_patch_validation_errors`) | PASSED (38/38 passed, 0 failed) | SQLite in-memory via FastAPI `TestClient`; live PostgreSQL + Redis Streams publisher not exercised |
| Post author can edit and soft-delete their own social posts | Non-owner cannot edit or delete another user's post | `social-service/test_post_mutations.py::test_non_owner_cannot_patch_or_delete` | PASSED | Gateway proxy `X-User-Id` header injection verified by gateway contract inspection only |
| Post author can edit and soft-delete their own social posts | Author soft-deletes their own post and it disappears from feed | `social-service/test_post_mutations.py::test_owner_soft_delete_hides_post_from_feed_and_returns_404_on_repeat` | PASSED | Verified via `GET /social/posts`, `GET /social/posts/{id}`, repeated `DELETE`, `PATCH`, and `OutboxEvent` persistence |
| OpenSpec artifacts structure | Strict OpenSpec validation | `openspec validate --all --strict --no-interactive` | PASSED (18/18 passed, 0 failed) | Structural validation only |
