"""Tests for owner PATCH and soft-DELETE post mutation endpoints."""

import sys
from uuid import uuid4

sys.path.insert(0, ".")

import database
import pytest
from database import get_db
from fastapi.testclient import TestClient
from main import app
from models import Base, OutboxEvent, Post
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

SQLALCHEMY_DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base.metadata.create_all(bind=engine)


def override_get_db():
    """Override database dependency for mutation tests."""
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


client = TestClient(app)


@pytest.fixture(autouse=True)
def setup_post_mutations_test():
    """Ensure isolated DB override and clean tables per test."""
    prev_session_local = database.SessionLocal
    prev_override = app.dependency_overrides.get(get_db)

    database.SessionLocal = TestingSessionLocal
    app.dependency_overrides[get_db] = override_get_db

    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield

    database.SessionLocal = prev_session_local
    if prev_override is not None:
        app.dependency_overrides[get_db] = prev_override
    else:
        app.dependency_overrides.pop(get_db, None)


def _create_post(user_id: str, content: str = "Initial workout log", scope: str = "public") -> dict:
    resp = client.post(
        "/social/posts",
        json={"content": content, "scope": scope, "attachments": []},
        headers={"X-User-Id": user_id},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_owner_can_patch_content_and_scope():
    """Author edits content and visibility scope of their own post."""
    author_uid = "firebase-author-1"
    created = _create_post(author_uid, content="Initial post", scope="public")
    post_id = created["id"]

    patch_resp = client.patch(
        f"/social/posts/{post_id}",
        json={"content": "  Updated workout PR!  ", "scope": "followers"},
        headers={"X-User-Id": author_uid},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    updated = patch_resp.json()
    assert updated["id"] == post_id
    assert updated["content"] == "Updated workout PR!"
    assert updated["scope"] == "followers"

    get_resp = client.get(f"/social/posts/{post_id}", headers={"X-User-Id": author_uid})
    assert get_resp.status_code == 200
    assert get_resp.json()["content"] == "Updated workout PR!"
    assert get_resp.json()["scope"] == "followers"

    db = TestingSessionLocal()
    try:
        events = db.query(OutboxEvent).filter(OutboxEvent.event_type == "social.post.updated").all()
        assert len(events) == 1
        assert events[0].payload["post_id"] == post_id
        assert events[0].payload["scope"] == "followers"
    finally:
        db.close()


def test_patch_validation_errors():
    """PATCH rejects empty body, blank content, overlong content, invalid scope, and invalid UUID."""
    author_uid = "firebase-author-2"
    created = _create_post(author_uid)
    post_id = created["id"]

    # Neither content nor scope provided -> 422
    resp_empty = client.patch(
        f"/social/posts/{post_id}",
        json={},
        headers={"X-User-Id": author_uid},
    )
    assert resp_empty.status_code == 422

    # Whitespace-only content -> 422
    resp_blank = client.patch(
        f"/social/posts/{post_id}",
        json={"content": "   "},
        headers={"X-User-Id": author_uid},
    )
    assert resp_blank.status_code == 422

    # Content > 5000 chars -> 422
    resp_long = client.patch(
        f"/social/posts/{post_id}",
        json={"content": "x" * 5001},
        headers={"X-User-Id": author_uid},
    )
    assert resp_long.status_code == 422

    # Invalid scope -> 422
    resp_scope = client.patch(
        f"/social/posts/{post_id}",
        json={"scope": "friends"},
        headers={"X-User-Id": author_uid},
    )
    assert resp_scope.status_code == 422

    # Invalid UUID -> 400
    resp_bad_uuid = client.patch(
        "/social/posts/not-a-uuid",
        json={"content": "Valid"},
        headers={"X-User-Id": author_uid},
    )
    assert resp_bad_uuid.status_code == 400


def test_non_owner_cannot_patch_or_delete():
    """Non-owner receives 403 on PATCH and DELETE, leaving post unmodified."""
    author_uid = "firebase-owner-a"
    other_uid = "firebase-other-b"
    created = _create_post(author_uid, content="Author content", scope="public")
    post_id = created["id"]

    patch_resp = client.patch(
        f"/social/posts/{post_id}",
        json={"content": "Hacked content"},
        headers={"X-User-Id": other_uid},
    )
    assert patch_resp.status_code == 403

    delete_resp = client.delete(
        f"/social/posts/{post_id}",
        headers={"X-User-Id": other_uid},
    )
    assert delete_resp.status_code == 403

    # Verify post is intact
    get_resp = client.get(f"/social/posts/{post_id}", headers={"X-User-Id": author_uid})
    assert get_resp.status_code == 200
    assert get_resp.json()["content"] == "Author content"


def test_owner_soft_delete_hides_post_from_feed_and_returns_404_on_repeat():
    """Author soft-deletes their own post; it disappears from feed and returns 404 thereafter."""
    author_uid = "firebase-owner-del"
    created = _create_post(author_uid, content="To be deleted", scope="public")
    post_id = created["id"]

    # Present in feed before delete
    feed_before = client.get("/social/posts?scope=home&limit=20", headers={"X-User-Id": author_uid})
    assert feed_before.status_code == 200
    assert any(p["id"] == post_id for p in feed_before.json()["posts"])

    # Soft delete
    del_resp = client.delete(f"/social/posts/{post_id}", headers={"X-User-Id": author_uid})
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"deleted": True, "id": post_id}

    # Verify deleted_at is set and outbox event recorded
    db = TestingSessionLocal()
    try:
        db_post = db.query(Post).filter(Post.id == post_id).first()
        assert db_post is not None
        assert db_post.deleted_at is not None

        events = db.query(OutboxEvent).filter(OutboxEvent.event_type == "social.post.deleted").all()
        assert len(events) == 1
        assert events[0].payload["post_id"] == post_id
    finally:
        db.close()

    # Excluded from GET /social/posts
    feed_after = client.get("/social/posts?scope=home&limit=20", headers={"X-User-Id": author_uid})
    assert feed_after.status_code == 200
    assert all(p["id"] != post_id for p in feed_after.json()["posts"])

    # GET /{post_id}, second DELETE, and PATCH return 404
    assert client.get(f"/social/posts/{post_id}", headers={"X-User-Id": author_uid}).status_code == 404
    assert client.delete(f"/social/posts/{post_id}", headers={"X-User-Id": author_uid}).status_code == 404
    assert (
        client.patch(
            f"/social/posts/{post_id}",
            json={"content": "After delete"},
            headers={"X-User-Id": author_uid},
        ).status_code
        == 404
    )

    # Missing post UUID returns 404 and invalid UUID returns 400
    assert client.delete(f"/social/posts/{uuid4()}", headers={"X-User-Id": author_uid}).status_code == 404
    assert client.delete("/social/posts/not-a-uuid", headers={"X-User-Id": author_uid}).status_code == 400
