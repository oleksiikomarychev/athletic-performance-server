import pytest


@pytest.mark.asyncio
async def test_crm_athlete_request_and_coach_accept(base_url, http_client, internal_secret_headers):
    coach_id = "e2e-coach"
    athlete_id = "e2e-athlete"
    coach_headers = {**internal_secret_headers, "X-User-Id": coach_id}
    athlete_headers = {**internal_secret_headers, "X-User-Id": athlete_id}

    # Unilateral creation by coach is forbidden
    resp_unilateral = await http_client.post(
        f"{base_url}/api/v1/crm/relationships/",
        headers={**coach_headers, "Content-Type": "application/json"},
        json={"athlete_id": athlete_id, "note": "Unilateral"},
    )
    assert resp_unilateral.status_code == 403

    # Athlete initiates request (requires coach coaching.enabled=True in E2E stack)
    await http_client.patch(
        f"{base_url}/api/v1/profile/me/coaching",
        headers={**coach_headers, "Content-Type": "application/json"},
        json={"enabled": True},
    )
    resp = await http_client.post(
        f"{base_url}/api/v1/crm/relationships/",
        headers={**athlete_headers, "Content-Type": "application/json"},
        json={"coach_id": coach_id, "note": "E2E request"},
    )
    assert resp.status_code == 200
    created = resp.json()
    link_id = created.get("id")
    assert isinstance(link_id, int)
    assert created.get("coach_id") == coach_id
    assert created.get("athlete_id") == athlete_id
    assert created.get("status") == "pending"

    # Coach accepts request -> accepted
    resp_accept = await http_client.patch(
        f"{base_url}/api/v1/crm/relationships/{link_id}/status",
        headers={**coach_headers, "Content-Type": "application/json"},
        json={"status": "accepted"},
    )
    assert resp_accept.status_code == 200
    assert resp_accept.json().get("status") == "accepted"

    resp_list = await http_client.get(
        f"{base_url}/api/v1/crm/relationships/my/athletes",
        headers=coach_headers,
    )
    assert resp_list.status_code == 200
    items = resp_list.json()
    assert any(item.get("id") == link_id for item in items)


@pytest.mark.asyncio
async def test_crm_analytics_coach_summary(base_url, http_client, internal_secret_headers):
    coach_id = "e2e-coach-analytics"
    headers = {**internal_secret_headers, "X-User-Id": coach_id}

    resp = await http_client.get(
        f"{base_url}/api/v1/crm/analytics/coaches/my/summary",
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data.get("coach_id") == coach_id
    assert "weeks" in data
    assert "total_athletes" in data
    assert "avg_sessions_per_week" in data
