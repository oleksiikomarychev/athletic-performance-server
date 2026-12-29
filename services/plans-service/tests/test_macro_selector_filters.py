"""Unit tests for plans-service macro_engine server-side selector filtering."""

from __future__ import annotations

import httpx
import pytest

from plans_service.services.macro_engine import MacroEngine


@pytest.mark.asyncio
async def test_ids_passes_server_filters_and_limit_500_in_single_request():
    eng = MacroEngine(None, "user-1")
    target = {
        "selector": {
            "value": {
                "movement_type": ["compound"],
                "muscle_group": ["Chest", "Back"],
                "region": ["upper"],
                "equipment": ["barbell", "dumbbells"],
                "equipment_detail": ["olympic_barbell"],
                "catalog_tier": ["core", "extended"],
            }
        }
    }
    captured_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.append(dict(request.url.params))
        return httpx.Response(
            200,
            json=[
                {
                    "id": 15,
                    "movement_type": "compound",
                    "muscle_group": "Chest",
                    "region": "upper",
                    "equipment": "barbell",
                    "equipment_detail": "olympic_barbell",
                    "catalog_tier": "core",
                },
                {
                    "id": 520,
                    "movement_type": "compound",
                    "muscle_group": "Back",
                    "region": "upper",
                    "equipment": "dumbbells",
                    "equipment_detail": "olympic_barbell",
                    "catalog_tier": "extended",
                },
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as eng.client:
        ids_first = await eng._ids(target)
        ids_cached = await eng._ids(target)

    assert ids_first == {15, 520}
    assert ids_cached == {15, 520}
    assert len(captured_params) == 1
    assert captured_params[0] == {
        "offset": "0",
        "limit": "500",
        "include_instructions": "false",
        "movement_type": "compound",
        "region": "upper",
        "muscle_group": "Chest,Back",
        "equipment": "barbell,dumbbells",
        "equipment_detail": "olympic_barbell",
        "catalog_tier": "core,extended",
    }


@pytest.mark.asyncio
async def test_ids_paginates_multi_page_when_500_returned():
    eng = MacroEngine(None, "user-1")
    target = {"selector": {"value": {"movement_type": ["compound"], "muscle_group": ["Legs"]}}}
    captured_params: list[dict[str, str]] = []

    page_1 = [{"id": i, "movement_type": "compound", "muscle_group": "Legs"} for i in range(1, 501)]
    page_2 = [
        {"id": 501, "movement_type": "compound", "muscle_group": "Legs"},
        {"id": 650, "movement_type": "compound", "muscle_group": "Legs"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        captured_params.append(params)
        if params["offset"] == "0":
            return httpx.Response(200, json=page_1)
        return httpx.Response(200, json=page_2)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as eng.client:
        ids = await eng._ids(target)

    assert len(ids) == 502
    assert 1 in ids
    assert 500 in ids
    assert 650 in ids
    assert len(captured_params) == 2
    assert [p["offset"] for p in captured_params] == ["0", "500"]
    assert all(
        p["limit"] == "500"
        and p["movement_type"] == "compound"
        and p["muscle_group"] == "Legs"
        and p["include_instructions"] == "false"
        for p in captured_params
    )


@pytest.mark.asyncio
async def test_ids_keeps_local_defense_in_depth_filter():
    eng = MacroEngine(None, "user-1")
    target = {
        "selector": {
            "value": {
                "equipment": ["barbell"],
                "custom_tag": ["competition"],
            }
        }
    }
    captured_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.append(dict(request.url.params))
        return httpx.Response(
            200,
            json=[
                {"id": 10, "equipment": "Barbell", "custom_tag": "Competition"},
                {"id": 11, "equipment": "barbell", "custom_tag": "accessory"},
                {"id": 12, "equipment": "machine", "custom_tag": "competition"},
            ],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as eng.client:
        ids = await eng._ids(target)

    assert ids == {10}
    assert captured_params[0]["equipment"] == "barbell"
    assert "custom_tag" not in captured_params[0]
