"""Isolated unit tests for agent-service exercise catalog consumers.

Note: These tests intentionally avoid importing ``agent_service.database`` or
``agent_service.main`` so no database connections or ``create_all`` calls occur.
"""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, patch

import httpx
import pytest

os.environ.setdefault("TESTING", "1")

from agent_service.config import Settings
from agent_service.schemas.user_data import UserDataInput
from agent_service.services import entity_resolver, mass_edit, plan_analysis, plan_generation


def _mock_async_client_factory(handler):
    real_async_client = httpx.AsyncClient

    def _factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    return _factory


# ---------------------------------------------------------------------------
# 1. plan_generation._get_available_exercises: cache isolation & core tier
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_plan_generation_cache_isolation_and_core_query():
    plan_generation._EXERCISES_CACHE.clear()
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        captured.append(params)
        eq = params.get("equipment", "")
        if eq == "bodyweight":
            return httpx.Response(200, json=[{"id": 1, "name": "Push-Up", "equipment": "bodyweight"}])
        if eq == "barbell,dumbbells":
            return httpx.Response(
                200,
                json=[
                    {"id": 15, "name": "Bench Press", "equipment": "barbell"},
                    {"id": 16, "name": "Dumbbell Curl", "equipment": "dumbbells"},
                ],
            )
        return httpx.Response(200, json=[{"id": 99, "name": "All Core", "equipment": "barbell"}])

    settings = Settings()
    user_bw = UserDataInput(goals=["strength"], available_equipment=["bodyweight"])
    user_gym = UserDataInput(goals=["strength"], available_equipment=["barbell", "dumbbells"])
    user_gym_reordered = UserDataInput(goals=["strength"], available_equipment=["Dumbbells", " Barbell "])

    try:
        with patch("httpx.AsyncClient", side_effect=_mock_async_client_factory(handler)):
            res_bw = await plan_generation._get_available_exercises(settings, user_bw)
            res_gym = await plan_generation._get_available_exercises(settings, user_gym)
            res_gym_cached = await plan_generation._get_available_exercises(settings, user_gym_reordered)
            res_all = await plan_generation._get_available_exercises(settings, None)
    finally:
        plan_generation._EXERCISES_CACHE.clear()

    assert [x["id"] for x in res_bw] == [1]
    assert [x["id"] for x in res_gym] == [15, 16]
    assert res_gym_cached == res_gym
    assert [x["id"] for x in res_all] == [99]

    assert len(captured) == 3
    assert captured[0] == {
        "catalog_tier": "core",
        "limit": "500",
        "include_instructions": "false",
        "equipment": "bodyweight",
    }
    assert captured[1] == {
        "catalog_tier": "core",
        "limit": "500",
        "include_instructions": "false",
        "equipment": "barbell,dumbbells",
    }
    assert captured[2] == {
        "catalog_tier": "core",
        "limit": "500",
        "include_instructions": "false",
    }


# ---------------------------------------------------------------------------
# 2. mass_edit: core + targeted search scoping & exercise_lookup
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mass_edit_fetch_core_and_targeted_search_without_dumping_1400():
    captured: list[dict[str, str]] = []

    core_items = [
        {
            "id": i,
            "name": f"Core Exercise {i}",
            "name_i18n": {"en": f"Core Exercise {i}", "uk": f"Базова вправа {i}"},
            "muscle_group": "Chest",
            "equipment": "barbell",
        }
        for i in range(1, 158)
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        captured.append(params)
        if params.get("catalog_tier") == "core":
            return httpx.Response(200, json=core_items)
        search_val = (params.get("search") or "").lower()
        if "kettlebell" in search_val or "swing" in search_val:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 912,
                        "name": "Kettlebell Swing",
                        "name_i18n": {"en": "Kettlebell Swing", "uk": "Махи гирею"},
                        "muscle_group": "Glutes",
                        "equipment": "dumbbells",
                    },
                    core_items[0],  # duplicate ID should be deduped
                ],
            )
        return httpx.Response(200, json=[])

    with patch("agent_service.services.mass_edit.httpx.AsyncClient", side_effect=_mock_async_client_factory(handler)):
        context = await mass_edit.fetch_exercise_definitions("Replace bench press with kettlebell swing")

    lines = context.splitlines()
    assert len(lines) == 158  # 157 core + 1 unique search match (never 1,400)
    assert "- Core Exercise 1 [Базова вправа 1] (ID: 1, Chest, barbell)" in lines
    assert "- Kettlebell Swing [Махи гирею] (ID: 912, Glutes, dumbbells)" in lines

    core_calls = [p for p in captured if p.get("catalog_tier") == "core"]
    search_calls = [p for p in captured if "search" in p]
    assert core_calls == [{"catalog_tier": "core", "limit": "500", "include_instructions": "false"}]
    assert len(search_calls) >= 1
    assert all(p["limit"] == "15" and p["include_instructions"] == "false" for p in search_calls)
    searched_tokens = {p["search"].lower() for p in search_calls}
    assert "kettlebell" in searched_tokens
    assert "replace" not in searched_tokens


@pytest.mark.asyncio
async def test_mass_edit_fetch_backward_compatible_without_prompt():
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(200, json=[{"id": 15, "name": "Bench Press"}])

    with patch("agent_service.services.mass_edit.httpx.AsyncClient", side_effect=_mock_async_client_factory(handler)):
        context = await mass_edit.fetch_exercise_definitions()

    assert context == "- Bench Press (ID: 15)"
    assert captured == [{"catalog_tier": "core", "limit": "500", "include_instructions": "false"}]


@pytest.mark.asyncio
async def test_mass_edit_exercise_lookup_uses_server_search():
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(
            200,
            json=[
                {
                    "id": 777,
                    "name": "Bulgarian Split Squat",
                    "name_i18n": {"en": "Bulgarian Split Squat", "uk": "Болгарський спліт-присід"},
                    "aliases": ["болгарские выпады"],
                }
            ],
        )

    tool = mass_edit.create_exercise_lookup_tool(user_id="u1", context_exercises=[])
    with patch("agent_service.services.mass_edit.httpx.AsyncClient", side_effect=_mock_async_client_factory(handler)):
        res = await tool.handler({"query": "спліт-присід", "limit": 5, "must_be_in_plan": False})

    assert len(res["items"]) == 1
    assert res["items"][0]["exercise_definition_id"] == 777
    assert captured == [{"search": "спліт-присід", "limit": "20", "include_instructions": "false"}]


# ---------------------------------------------------------------------------
# 3. plan_analysis: batch lookup by ids & paginated fallback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_plan_analysis_fetches_definitions_in_200_id_batches():
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        captured.append(params)
        req_ids = [int(x) for x in params["ids"].split(",")]
        return httpx.Response(200, json=[{"id": i, "name": f"Ex {i}", "muscle_group": "Legs"} for i in req_ids])

    with patch(
        "agent_service.services.plan_analysis.httpx.AsyncClient",
        side_effect=_mock_async_client_factory(handler),
    ):
        empty_map = await plan_analysis.fetch_exercise_definitions_map([])
        result = await plan_analysis.fetch_exercise_definitions_map(range(1, 451))

    assert empty_map == {}
    assert len(result) == 450
    assert result[450]["name"] == "Ex 450"
    assert len(captured) == 3
    assert [len(p["ids"].split(",")) for p in captured] == [200, 200, 50]
    assert all(p["include_instructions"] == "false" for p in captured)


@pytest.mark.asyncio
async def test_plan_analysis_paginates_cleanly_when_exercise_ids_none():
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        captured.append(params)
        offset = int(params["offset"])
        if offset == 0:
            return httpx.Response(200, json=[{"id": i, "name": f"Ex {i}"} for i in range(1, 501)])
        return httpx.Response(200, json=[{"id": 501, "name": "Ex 501"}])

    with patch(
        "agent_service.services.plan_analysis.httpx.AsyncClient",
        side_effect=_mock_async_client_factory(handler),
    ):
        result = await plan_analysis.fetch_exercise_definitions_map()

    assert len(result) == 501
    assert 501 in result
    assert captured == [
        {"limit": "500", "offset": "0", "include_instructions": "false"},
        {"limit": "500", "offset": "500", "include_instructions": "false"},
    ]


@pytest.mark.asyncio
async def test_generate_plan_analysis_passes_only_plan_exercise_ids():
    captured_ids: list[set[int]] = []

    async def fake_fetch_defs(exercise_ids=None):
        captured_ids.append(set(exercise_ids or ()))
        return {
            500: {"id": 500, "name": "Hack Squat", "muscle_group": "Legs"},
            650: {"id": 650, "name": "Cable Fly", "muscle_group": "Chest"},
        }

    with (
        patch(
            "agent_service.services.plan_analysis.fetch_calendar_plan_details",
            new=AsyncMock(return_value={"name": "Hypertrophy", "duration_weeks": 4}),
        ),
        patch(
            "agent_service.services.plan_analysis.fetch_flattened_calendar_workouts",
            new=AsyncMock(
                return_value=[
                    {
                        "meso_id": 1,
                        "meso_name": "M1",
                        "micro_id": 1,
                        "micro_name": "W1",
                        "micro_days_count": 7,
                        "exercises": [
                            {"exercise_definition_id": 500, "sets": [{"volume": 10, "intensity": 75, "effort": 8}]},
                            {"exercise_definition_id": 650, "sets": [{"volume": 12, "intensity": 70, "effort": 8}]},
                        ],
                    }
                ]
            ),
        ),
        patch("agent_service.services.plan_analysis.fetch_exercise_definitions_map", side_effect=fake_fetch_defs),
        patch(
            "agent_service.services.plan_analysis.generate_structured_output",
            new=AsyncMock(return_value={"summary": "Solid", "recommendations": ["Keep going"]}),
        ) as mock_llm,
    ):
        result = await plan_analysis.generate_plan_analysis(user_id="u1", calendar_plan_id=10)

    assert result["summary"] == "Solid"
    assert captured_ids == [{500, 650}]
    prompt_arg = mock_llm.await_args.kwargs["prompt"]
    assert "Hack Squat (Legs)" in prompt_arg
    assert "Cable Fly (Chest)" in prompt_arg


# ---------------------------------------------------------------------------
# 4. entity_resolver: per-name search queries & core fallback
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_entity_resolver_queries_each_name_individually():
    captured_urls: list[str] = []
    captured_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        params = dict(request.url.params)
        captured_params.append(params)
        if params.get("search") == "Bench":
            return httpx.Response(200, json=[{"id": 15, "name": "Bench"}])
        if params.get("search") == "Squat":
            return httpx.Response(200, json=[{"id": 35, "name": "Squat"}, {"id": 15, "name": "Bench"}])
        if params.get("search") == "Broken":
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json=[])

    with patch(
        "agent_service.services.entity_resolver.httpx.AsyncClient",
        side_effect=_mock_async_client_factory(handler),
    ):
        items = await entity_resolver._fetch_exercise_definitions_by_names(["Bench", "Squat", "bench", "Broken"])

    assert [i["id"] for i in items] == [15, 35]
    assert len(captured_params) == 3
    assert {p["search"] for p in captured_params} == {"Bench", "Squat", "Broken"}
    assert all(p["limit"] == "10" and p["include_instructions"] == "false" for p in captured_params)
    # Ensure no request ever combined multiple search= parameters in one URL
    assert all(url.count("search=") == 1 for url in captured_urls)


@pytest.mark.asyncio
async def test_entity_resolver_fallback_uses_core_tier_limit_500():
    captured: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(dict(request.url.params))
        return httpx.Response(200, json=[{"id": 15, "name": "Bench Press"}])

    with patch(
        "agent_service.services.entity_resolver.httpx.AsyncClient",
        side_effect=_mock_async_client_factory(handler),
    ):
        items = await entity_resolver._fetch_exercise_definitions_json()

    assert items == [{"id": 15, "name": "Bench Press"}]
    assert captured == [{"catalog_tier": "core", "limit": "500", "include_instructions": "false"}]
