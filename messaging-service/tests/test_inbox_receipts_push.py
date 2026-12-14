"""Tests for inbox metadata, read receipts, before pagination, and push token registration."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from models import Channel, ChannelMember, Message
from sqlalchemy.orm import Session
from utils import firebase_uid_to_uuid


def test_inbox_last_message_and_unread_count_decrement_after_read_ack(
    client: TestClient,
    db_session: Session,
) -> None:
    user_a = "coach-user-a"
    user_b = "athlete-user-b"

    # Create direct channel between user A and user B
    create_resp = client.post(
        "/messaging/channels",
        json={"type": "direct", "members": [user_a, user_b]},
        headers={"X-User-Id": user_a},
    )
    assert create_resp.status_code == 201
    channel_id = create_resp.json()["id"]

    # Initially no messages -> last_message is None and unread_count == 0
    initial_inbox = client.get("/messaging/channels", headers={"X-User-Id": user_b})
    assert initial_inbox.status_code == 200
    assert initial_inbox.json()["channels"][0]["last_message"] is None
    assert initial_inbox.json()["channels"][0]["unread_count"] == 0

    # User A sends 2 messages
    msg1_resp = client.post(
        f"/messaging/channels/{channel_id}/messages",
        json={"content": "First coaching note", "kind": "text"},
        headers={"X-User-Id": user_a},
    )
    assert msg1_resp.status_code == 201
    msg1_id = msg1_resp.json()["id"]

    msg2_resp = client.post(
        f"/messaging/channels/{channel_id}/messages",
        json={"content": "Second coaching note", "kind": "text"},
        headers={"X-User-Id": user_a},
    )
    assert msg2_resp.status_code == 201
    msg2_id = msg2_resp.json()["id"]

    # Also add a soft-deleted message from user A to ensure it is excluded
    deleted_msg = Message(
        id=uuid4(),
        channel_id=UUID(channel_id),
        sender_id=firebase_uid_to_uuid(user_a),
        content="Deleted message should not appear",
        kind="text",
        attachments=[],
        created_at=datetime.utcnow() + timedelta(seconds=5),
        deleted_at=datetime.utcnow() + timedelta(seconds=6),
    )
    db_session.add(deleted_msg)
    db_session.commit()

    # User A (sender) sees unread_count == 0
    inbox_a = client.get("/messaging/channels", headers={"X-User-Id": user_a})
    assert inbox_a.status_code == 200
    ch_a = inbox_a.json()["channels"][0]
    assert ch_a["unread_count"] == 0
    assert ch_a["last_message"]["content"] == "Second coaching note"
    assert ch_a["last_message"]["id"] == msg2_id

    # User B (recipient) sees unread_count == 2 and latest non-deleted preview
    inbox_b = client.get("/messaging/channels", headers={"X-User-Id": user_b})
    assert inbox_b.status_code == 200
    ch_b = inbox_b.json()["channels"][0]
    assert ch_b["unread_count"] == 2
    assert ch_b["last_message"]["content"] == "Second coaching note"
    assert ch_b["last_message"]["kind"] == "text"

    # Acknowledging as 'delivered' does NOT decrement unread_count
    deliv_resp = client.post(
        f"/messaging/messages/{msg1_id}/ack",
        json={"status": "delivered"},
        headers={"X-User-Id": user_b},
    )
    assert deliv_resp.status_code == 201
    inbox_b_after_delivered = client.get("/messaging/channels", headers={"X-User-Id": user_b})
    assert inbox_b_after_delivered.json()["channels"][0]["unread_count"] == 2

    # Acknowledge msg1 as 'read' -> unread_count becomes 1
    ack1 = client.post(
        f"/messaging/messages/{msg1_id}/ack",
        json={"status": "read"},
        headers={"X-User-Id": user_b},
    )
    assert ack1.status_code == 201
    inbox_b_after_ack1 = client.get("/messaging/channels", headers={"X-User-Id": user_b})
    assert inbox_b_after_ack1.json()["channels"][0]["unread_count"] == 1

    # Acknowledge msg2 as 'read' -> unread_count becomes 0
    ack2 = client.post(
        f"/messaging/messages/{msg2_id}/ack",
        json={"status": "read"},
        headers={"X-User-Id": user_b},
    )
    assert ack2.status_code == 201
    inbox_b_after_ack2 = client.get("/messaging/channels", headers={"X-User-Id": user_b})
    assert inbox_b_after_ack2.json()["channels"][0]["unread_count"] == 0


def test_channels_ordered_by_recent_activity_and_cursor_pagination(
    client: TestClient,
    db_session: Session,
) -> None:
    user_id = "inbox-owner"
    user_uuid = firebase_uid_to_uuid(user_id)
    base_time = datetime(2026, 12, 1, 10, 0, 0)

    ch_old = Channel(
        id=uuid4(),
        type="group",
        name="Older Channel",
        channel_metadata={},
        created_at=base_time,
        updated_at=base_time,
    )
    ch_mid = Channel(
        id=uuid4(),
        type="group",
        name="Middle Channel",
        channel_metadata={},
        created_at=base_time + timedelta(minutes=1),
        updated_at=base_time + timedelta(minutes=1),
    )
    ch_new = Channel(
        id=uuid4(),
        type="group",
        name="Newest Channel",
        channel_metadata={},
        created_at=base_time + timedelta(minutes=2),
        updated_at=base_time + timedelta(minutes=2),
    )
    db_session.add_all(
        [
            ch_old,
            ch_mid,
            ch_new,
            ChannelMember(channel_id=ch_old.id, user_id=user_uuid),
            ChannelMember(channel_id=ch_mid.id, user_id=user_uuid),
            ChannelMember(channel_id=ch_new.id, user_id=user_uuid),
        ]
    )
    db_session.commit()

    # Sending a message in ch_old bumps its updated_at so it moves to the top
    send_resp = client.post(
        f"/messaging/channels/{ch_old.id}/messages",
        json={"content": "Reviving older channel"},
        headers={"X-User-Id": user_id},
    )
    assert send_resp.status_code == 201

    # Paginate with limit=2
    page1 = client.get("/messaging/channels?limit=2", headers={"X-User-Id": user_id})
    assert page1.status_code == 200
    data1 = page1.json()
    assert data1["has_more"] is True
    assert data1["cursor"] is not None
    assert [c["id"] for c in data1["channels"]] == [str(ch_old.id), str(ch_new.id)]

    page2 = client.get(
        f"/messaging/channels?limit=2&cursor={data1['cursor']}",
        headers={"X-User-Id": user_id},
    )
    assert page2.status_code == 200
    data2 = page2.json()
    assert data2["has_more"] is False
    assert data2["cursor"] is None
    assert [c["id"] for c in data2["channels"]] == [str(ch_mid.id)]


def test_messages_before_pagination(client: TestClient, db_session: Session) -> None:
    user_id = "pager-user"
    user_uuid = firebase_uid_to_uuid(user_id)
    ch_id = uuid4()
    base_time = datetime(2026, 12, 10, 12, 0, 0)

    channel = Channel(id=ch_id, type="group", name="History Room", channel_metadata={})
    member = ChannelMember(channel_id=ch_id, user_id=user_uuid)
    msgs = [
        Message(
            id=uuid4(),
            channel_id=ch_id,
            sender_id=user_uuid,
            content=f"msg-{i}",
            kind="text",
            attachments=[],
            created_at=base_time + timedelta(minutes=i),
        )
        for i in range(1, 6)
    ]
    db_session.add_all([channel, member, *msgs])
    db_session.commit()

    # Fetch first page (newest 2 messages)
    p1 = client.get(f"/messaging/channels/{ch_id}/messages?limit=2&sort=desc", headers={"X-User-Id": user_id})
    assert p1.status_code == 200
    d1 = p1.json()
    assert [m["content"] for m in d1["messages"]] == ["msg-5", "msg-4"]
    assert d1["has_more"] is True
    assert d1["cursor"] is not None

    # Fetch older page using before=cursor
    p2 = client.get(
        f"/messaging/channels/{ch_id}/messages?limit=2&sort=desc&before={d1['cursor']}",
        headers={"X-User-Id": user_id},
    )
    assert p2.status_code == 200
    d2 = p2.json()
    assert [m["content"] for m in d2["messages"]] == ["msg-3", "msg-2"]
    assert d2["has_more"] is True
    assert d2["cursor"] is not None

    # Fetch final oldest page
    p3 = client.get(
        f"/messaging/channels/{ch_id}/messages?limit=2&sort=desc&before={d2['cursor']}",
        headers={"X-User-Id": user_id},
    )
    assert p3.status_code == 200
    d3 = p3.json()
    assert [m["content"] for m in d3["messages"]] == ["msg-1"]
    assert d3["has_more"] is False
    assert d3["cursor"] is None


def test_push_tokens_upsert_and_access_isolation(client: TestClient) -> None:
    user_a = "push-user-a"
    user_b = "push-user-b"
    token = "fcm-token-abc"

    # Missing X-User-Id is rejected with 401
    unauth = client.post("/messaging/push-tokens", json={"token": token, "platform": "ios"})
    assert unauth.status_code == 401

    # Invalid platform is rejected with 422
    bad_platform = client.post(
        "/messaging/push-tokens",
        json={"token": token, "platform": "blackberry"},
        headers={"X-User-Id": user_a},
    )
    assert bad_platform.status_code == 422

    # User A registers token
    reg1 = client.post(
        "/messaging/push-tokens",
        json={"token": token, "platform": "ios"},
        headers={"X-User-Id": user_a},
    )
    assert reg1.status_code == 201
    row1 = reg1.json()
    assert row1["token"] == token
    assert row1["platform"] == "ios"

    # Idempotent upsert for same (user_a, token) updates platform without duplicating row
    reg2 = client.post(
        "/messaging/push-tokens",
        json={"token": token, "platform": "android"},
        headers={"X-User-Id": user_a},
    )
    assert reg2.status_code == 201
    row2 = reg2.json()
    assert row2["id"] == row1["id"]
    assert row2["platform"] == "android"

    # User B sees empty list and gets 404 when trying to delete User A's token
    list_b = client.get("/messaging/push-tokens", headers={"X-User-Id": user_b})
    assert list_b.status_code == 200
    assert list_b.json()["tokens"] == []

    del_b = client.delete(f"/messaging/push-tokens/{token}", headers={"X-User-Id": user_b})
    assert del_b.status_code == 404

    # User A sees exactly 1 token and can delete it
    list_a = client.get("/messaging/push-tokens", headers={"X-User-Id": user_a})
    assert list_a.status_code == 200
    assert len(list_a.json()["tokens"]) == 1
    assert list_a.json()["tokens"][0]["token"] == token

    del_a = client.delete(f"/messaging/push-tokens/{token}", headers={"X-User-Id": user_a})
    assert del_a.status_code == 200

    list_a_after = client.get("/messaging/push-tokens", headers={"X-User-Id": user_a})
    assert list_a_after.status_code == 200
    assert list_a_after.json()["tokens"] == []

    # Deleting again returns 404
    del_a_again = client.delete(f"/messaging/push-tokens/{token}", headers={"X-User-Id": user_a})
    assert del_a_again.status_code == 404
