"""Unit and integration tests for WebSocket auth, UID normalization, and real-time broadcast."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
import websocket_handler
from config import settings
from fastapi.testclient import TestClient
from models import Channel, ChannelMember, Message
from sqlalchemy.orm import Session
from starlette.websockets import WebSocketDisconnect
from utils import firebase_uid_to_uuid


def _create_channel_with_members(db_session: Session, member_uids: list[str]) -> UUID:
    ch_id = uuid4()
    channel = Channel(id=ch_id, type="direct", name=None, channel_metadata={})
    db_session.add(channel)
    for uid in member_uids:
        db_session.add(ChannelMember(channel_id=ch_id, user_id=firebase_uid_to_uuid(uid)))
    db_session.commit()
    return ch_id


@pytest.fixture(autouse=True)
def _isolate_ws_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Reset ConnectionManager state and stub Redis presence helpers between tests."""
    websocket_handler.manager.user_connections.clear()
    websocket_handler.manager.channel_rooms.clear()
    websocket_handler.manager.connection_users.clear()
    websocket_handler.manager.connection_heartbeats.clear()

    monkeypatch.setattr(websocket_handler, "set_user_presence", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(websocket_handler, "delete_user_presence", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(websocket_handler, "update_user_presence_ttl", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(settings, "ws_allow_unverified_user_id", False)
    monkeypatch.setattr(settings, "internal_gateway_secret", None)
    monkeypatch.setattr(settings, "firebase_project_id", "workout-prod-project")
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)


def test_ws_rejects_unverified_user_id_by_default(client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect("/messaging/ws?user_id=firebase_uid_1"),
    ):
        pass

    assert exc_info.value.code == 4401
    assert websocket_handler.manager.user_connections == {}


def test_ws_rejects_invalid_token_with_4401(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _reject_token(token: str) -> str | None:
        return None

    monkeypatch.setattr(websocket_handler, "_verify_firebase_token", _reject_token)

    with pytest.raises(WebSocketDisconnect) as exc_info, client.websocket_connect("/messaging/ws?token=bad-jwt-token"):
        pass

    assert exc_info.value.code == 4401
    assert websocket_handler.manager.user_connections == {}


def test_ws_authenticated_firebase_uid_normalizes_and_joins_channel(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    athlete_uid = "firebase_athlete_1"
    coach_uid = "firebase_coach_1"
    ch_id = _create_channel_with_members(db_session, [athlete_uid, coach_uid])
    expected_uuid_str = str(firebase_uid_to_uuid(athlete_uid))

    async def _fake_verify(token: str) -> str | None:
        return athlete_uid if token == "valid-athlete-jwt" else None

    monkeypatch.setattr(websocket_handler, "_verify_firebase_token", _fake_verify)

    with client.websocket_connect("/messaging/ws?token=valid-athlete-jwt") as ws:
        ws.send_json({"type": "join_channel", "channel_id": str(ch_id)})
        ack = ws.receive_json()

    assert ack == {
        "type": "joined",
        "channel_id": str(ch_id),
        "user_id": expected_uuid_str,
    }


def test_ws_trusted_internal_gateway_secret_authenticates_and_normalizes(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    athlete_uid = "firebase_athlete_gateway"
    coach_uid = "firebase_coach_gateway"
    ch_id = _create_channel_with_members(db_session, [athlete_uid, coach_uid])
    expected_uuid_str = str(firebase_uid_to_uuid(athlete_uid))

    monkeypatch.setattr(settings, "internal_gateway_secret", "super-secret-internal")

    with client.websocket_connect(
        "/messaging/ws",
        headers={
            "X-Internal-Secret": "super-secret-internal",
            "X-User-Id": athlete_uid,
        },
    ) as ws:
        ws.send_json({"type": "join_channel", "channel_id": str(ch_id)})
        ack = ws.receive_json()

    assert ack == {
        "type": "joined",
        "channel_id": str(ch_id),
        "user_id": expected_uuid_str,
    }


def test_ws_non_member_cannot_join_or_send_message(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ch_id = _create_channel_with_members(db_session, ["firebase_athlete_1", "firebase_coach_1"])
    outsider_uid = "firebase_outsider_99"

    async def _fake_verify(token: str) -> str | None:
        return outsider_uid if token == "outsider-jwt" else None

    monkeypatch.setattr(websocket_handler, "_verify_firebase_token", _fake_verify)

    with client.websocket_connect("/messaging/ws?token=outsider-jwt") as ws:
        ws.send_json({"type": "join_channel", "channel_id": str(ch_id)})
        join_err = ws.receive_json()

        ws.send_json(
            {
                "type": "send_message",
                "channel_id": str(ch_id),
                "content": "Unauthorized hello",
                "kind": "text",
            }
        )
        send_err = ws.receive_json()

    assert join_err["type"] == "error"
    assert join_err["code"] == "NOT_MEMBER"
    assert send_err["type"] == "error"
    assert send_err["code"] == "NOT_MEMBER"
    assert db_session.query(Message).filter(Message.channel_id == ch_id).count() == 0


def _receive_until_type(ws, expected_type: str, max_frames: int = 5) -> dict:
    """Read frames until a frame of expected_type arrives (ignoring presence/user_joined)."""
    seen: list[dict] = []
    for _ in range(max_frames):
        frame = ws.receive_json()
        if frame.get("type") == expected_type:
            return frame
        seen.append(frame)
    raise AssertionError(f"Did not receive frame type={expected_type!r}; saw={seen!r}")


def test_ws_send_message_commits_and_broadcasts_to_joined_members(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    athlete_uid = "firebase_athlete_a"
    coach_uid = "firebase_coach_b"
    ch_id = _create_channel_with_members(db_session, [athlete_uid, coach_uid])
    athlete_uuid = firebase_uid_to_uuid(athlete_uid)

    token_map = {
        "jwt-athlete": athlete_uid,
        "jwt-coach": coach_uid,
    }

    async def _fake_verify(token: str) -> str | None:
        return token_map.get(token)

    monkeypatch.setattr(websocket_handler, "_verify_firebase_token", _fake_verify)

    with (
        client.websocket_connect("/messaging/ws?token=jwt-athlete") as ws_a,
        client.websocket_connect("/messaging/ws?token=jwt-coach") as ws_b,
    ):
        ws_a.send_json({"type": "join_channel", "channel_id": str(ch_id)})
        ack_a = _receive_until_type(ws_a, "joined")
        assert ack_a["channel_id"] == str(ch_id)

        ws_b.send_json({"type": "join_channel", "channel_id": str(ch_id)})
        ack_b = _receive_until_type(ws_b, "joined")
        assert ack_b["channel_id"] == str(ch_id)

        ws_a.send_json(
            {
                "type": "send_message",
                "channel_id": str(ch_id),
                "content": "Ready for squat day",
                "kind": "text",
            }
        )

        msg_a = _receive_until_type(ws_a, "message")
        msg_b = _receive_until_type(ws_b, "message")

    for frame in (msg_a, msg_b):
        assert frame["type"] == "message"
        assert frame["id"] == frame["message_id"]
        assert frame["channel_id"] == str(ch_id)
        assert frame["sender_id"] == str(athlete_uuid)
        assert frame["content"] == "Ready for squat day"
        assert frame["kind"] == "text"
        assert frame["created_at"] == frame["timestamp"]
        assert frame["created_at"]

    db_session.expire_all()
    persisted = db_session.query(Message).filter(Message.channel_id == ch_id).all()
    assert len(persisted) == 1
    assert str(persisted[0].id) == msg_a["id"]
    assert persisted[0].sender_id == athlete_uuid
    assert persisted[0].content == "Ready for squat day"


def test_rest_post_message_commits_and_broadcasts_to_ws_members(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    athlete_uid = "firebase_athlete_rest"
    coach_uid = "firebase_coach_ws"
    ch_id = _create_channel_with_members(db_session, [athlete_uid, coach_uid])
    athlete_uuid_str = str(firebase_uid_to_uuid(athlete_uid))

    async def _fake_verify(token: str) -> str | None:
        return coach_uid if token == "jwt-coach-ws" else None

    monkeypatch.setattr(websocket_handler, "_verify_firebase_token", _fake_verify)

    with client.websocket_connect("/messaging/ws?token=jwt-coach-ws") as ws_coach:
        ws_coach.send_json({"type": "join_channel", "channel_id": str(ch_id)})
        ack = ws_coach.receive_json()
        assert ack["type"] == "joined"

        resp = client.post(
            f"/messaging/channels/{ch_id}/messages",
            json={"content": "Sent via REST fallback", "kind": "text", "attachments": []},
            headers={"X-User-Id": athlete_uid},
        )
        assert resp.status_code == 201
        rest_data = resp.json()

        ws_frame = ws_coach.receive_json()

    assert ws_frame["type"] == "message"
    assert ws_frame["id"] == rest_data["id"]
    assert ws_frame["message_id"] == rest_data["id"]
    assert ws_frame["channel_id"] == str(ch_id)
    assert ws_frame["sender_id"] == athlete_uuid_str
    assert ws_frame["content"] == "Sent via REST fallback"
    assert ws_frame["kind"] == "text"
    assert ws_frame["created_at"] == ws_frame["timestamp"]


def test_ws_firebase_fail_closed_when_project_id_missing(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Empty FIREBASE_PROJECT_ID must fail closed with 4401 without calling verify_firebase_token."""
    monkeypatch.setattr(settings, "firebase_project_id", None)
    monkeypatch.delenv("FIREBASE_PROJECT_ID", raising=False)

    called = False

    def _should_not_be_called(*_args, **_kwargs):
        nonlocal called
        called = True
        return {"uid": "should-not-pass"}

    monkeypatch.setattr(websocket_handler, "_firebase_request", object())
    monkeypatch.setattr(
        websocket_handler,
        "google_id_token",
        type("_Stub", (), {"verify_firebase_token": staticmethod(_should_not_be_called)})(),
    )

    with pytest.raises(WebSocketDisconnect) as exc_info, client.websocket_connect("/messaging/ws?token=any-jwt"):
        pass

    assert exc_info.value.code == 4401
    assert called is False
    assert websocket_handler.manager.user_connections == {}


def test_ws_firebase_rejects_foreign_project_token_with_4401(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid Firebase token from a different project must be rejected with 4401."""
    monkeypatch.setattr(settings, "firebase_project_id", "my-workout-project")
    captured_audiences: list[str | None] = []

    def _foreign_verify(token: str, request, audience: str | None = None):
        captured_audiences.append(audience)
        # Simulate token belonging to a foreign project even if library returned claims
        return {
            "uid": "foreign-user",
            "aud": "other-firebase-project",
            "iss": "https://securetoken.google.com/other-firebase-project",
        }

    monkeypatch.setattr(websocket_handler, "_firebase_request", object())
    monkeypatch.setattr(
        websocket_handler,
        "google_id_token",
        type("_Stub", (), {"verify_firebase_token": staticmethod(_foreign_verify)})(),
    )

    with (
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect("/messaging/ws?token=foreign-project-jwt"),
    ):
        pass

    assert exc_info.value.code == 4401
    assert captured_audiences == ["my-workout-project"]
    assert websocket_handler.manager.user_connections == {}


def test_ws_firebase_accepts_valid_project_token_with_audience(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid Firebase token with matching aud/iss connects and normalizes UID."""
    athlete_uid = "firebase_athlete_verified"
    ch_id = _create_channel_with_members(db_session, [athlete_uid, "firebase_coach_verified"])
    expected_uuid_str = str(firebase_uid_to_uuid(athlete_uid))

    monkeypatch.setattr(settings, "firebase_project_id", "my-workout-project")
    captured_audiences: list[str | None] = []

    def _valid_verify(token: str, request, audience: str | None = None):
        captured_audiences.append(audience)
        assert token == "valid-project-jwt"
        assert audience == "my-workout-project"
        return {
            "uid": athlete_uid,
            "aud": "my-workout-project",
            "iss": "https://securetoken.google.com/my-workout-project",
        }

    monkeypatch.setattr(websocket_handler, "_firebase_request", object())
    monkeypatch.setattr(
        websocket_handler,
        "google_id_token",
        type("_Stub", (), {"verify_firebase_token": staticmethod(_valid_verify)})(),
    )

    with client.websocket_connect("/messaging/ws?token=valid-project-jwt") as ws:
        ws.send_json({"type": "join_channel", "channel_id": str(ch_id)})
        ack = ws.receive_json()

    assert captured_audiences == ["my-workout-project"]
    assert ack == {
        "type": "joined",
        "channel_id": str(ch_id),
        "user_id": expected_uuid_str,
    }
