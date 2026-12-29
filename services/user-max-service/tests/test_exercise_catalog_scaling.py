"""Unit tests for user-max-service exercise catalog pagination and scaling."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

import httpx
import pytest

from user_max_service.models import UserMax
from user_max_service.services import analysis_service, exercise_service


@pytest.fixture(autouse=True)
def _reset_exercise_meta_cache():
    exercise_service._EX_META_CACHE = None
    exercise_service._EX_META_CACHE_TS = None
    yield
    exercise_service._EX_META_CACHE = None
    exercise_service._EX_META_CACHE_TS = None


def _make_catalog(total: int) -> list[dict]:
    items = []
    for ex_id in range(1, total + 1):
        items.append(
            {
                "id": ex_id,
                "name": f"Exercise {ex_id}",
                "muscle_group": "Legs" if ex_id % 2 == 0 else "Chest",
                "equipment": "barbell" if ex_id % 3 == 0 else "dumbbells",
                "movement_type": "compound",
                "region": "lower" if ex_id % 2 == 0 else "upper",
                "target_muscles": ["quads"] if ex_id % 2 == 0 else ["pectoralis_major"],
                "synergist_muscles": ["glutes"] if ex_id % 2 == 0 else ["triceps"],
            }
        )
    return items


def test_get_all_exercises_meta_sync_paginates_beyond_500():
    catalog = _make_catalog(651)
    requests_seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        requests_seen.append(params)
        offset = int(params["offset"])
        limit = int(params["limit"])
        return httpx.Response(200, json=catalog[offset : offset + limit])

    real_client = httpx.Client

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    with patch("user_max_service.services.exercise_service.httpx.Client", side_effect=client_factory):
        result = exercise_service.get_all_exercises_meta()
        cached_result = exercise_service.get_all_exercises_meta()

    assert len(result) == 651
    assert cached_result == result
    by_id = {item["id"]: item for item in result}
    assert 500 in by_id
    assert 650 in by_id
    assert by_id[650]["name"] == "Exercise 650"

    assert len(requests_seen) == 2
    assert requests_seen[0] == {"limit": "500", "offset": "0", "include_instructions": "false"}
    assert requests_seen[1] == {"limit": "500", "offset": "500", "include_instructions": "false"}


@pytest.mark.asyncio
async def test_get_all_exercises_meta_async_paginates_beyond_500():
    catalog = _make_catalog(651)
    requests_seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        requests_seen.append(params)
        offset = int(params["offset"])
        limit = int(params["limit"])
        return httpx.Response(200, json=catalog[offset : offset + limit])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        with patch("user_max_service.services.exercise_service.get_async_client", return_value=mock_client):
            result = await exercise_service.get_all_exercises_meta_async()

    assert len(result) == 651
    by_id = {item["id"]: item for item in result}
    assert 500 in by_id
    assert 650 in by_id
    assert len(requests_seen) == 2
    assert requests_seen[0] == {"limit": "500", "offset": "0", "include_instructions": "false"}
    assert requests_seen[1] == {"limit": "500", "offset": "500", "include_instructions": "false"}


def test_get_all_exercises_meta_stops_after_single_small_page():
    catalog = _make_catalog(12)
    requests_seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(dict(request.url.params))
        return httpx.Response(200, json=catalog)

    real_client = httpx.Client

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    with patch("user_max_service.services.exercise_service.httpx.Client", side_effect=client_factory):
        result = exercise_service.get_all_exercises_meta()

    assert len(result) == 12
    assert len(requests_seen) == 1
    assert requests_seen[0]["offset"] == "0"


def test_get_all_exercises_meta_respects_max_pages_guard():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        offset = int(request.url.params["offset"])
        page = [{"id": offset + i + 1, "name": f"Ex {offset + i + 1}"} for i in range(500)]
        return httpx.Response(200, json=page)

    real_client = httpx.Client

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    with patch("user_max_service.services.exercise_service.httpx.Client", side_effect=client_factory):
        result = exercise_service.get_all_exercises_meta()

    assert calls == exercise_service._EX_META_MAX_PAGES
    assert len(result) == exercise_service._EX_META_MAX_PAGES * exercise_service._EX_META_PAGE_SIZE


def test_analysis_service_resolves_extended_ids_above_50_and_500():
    catalog = _make_catalog(651)

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params["offset"])
        limit = int(request.url.params["limit"])
        return httpx.Response(200, json=catalog[offset : offset + limit])

    real_client = httpx.Client

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    with patch("user_max_service.services.exercise_service.httpx.Client", side_effect=client_factory):
        index = analysis_service._build_exercise_meta_index()
        assert 500 in index
        assert 650 in index
        assert index[500]["target_muscles"] == ["quads"]
        assert index[650]["movement_type"] == "compound"

        today = date.today()
        trends = analysis_service._compute_trends(
            [
                UserMax(user_id="u1", exercise_id=500, max_weight=120, rep_max=5, true_1rm=140.0, date=today),
                UserMax(user_id="u1", exercise_id=650, max_weight=100, rep_max=5, true_1rm=116.7, date=today),
            ],
            recent_days=30,
            synergist_weight=0.5,
        )

    assert "quads" in trends
    assert "glutes" in trends
    assert trends["quads"]["recent_avg"] is not None


def test_stale_cache_returned_on_error_after_ttl():
    exercise_service._EX_META_CACHE = [{"id": 500, "name": "Cached Extended"}]
    exercise_service._EX_META_CACHE_TS = 0.0

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="Service unavailable")

    real_client = httpx.Client

    def client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    with patch("user_max_service.services.exercise_service.httpx.Client", side_effect=client_factory):
        result = exercise_service.get_all_exercises_meta(max_retries=1, retry_delay=0.0)

    assert result == [{"id": 500, "name": "Cached Extended"}]
