"""Tests for coach eligibility threshold and author public plans in plans-service."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from plans_service.routers.coach_eligibility import (
    get_coaching_eligibility_threshold,
    get_my_coaching_eligibility,
    list_author_public_plans,
)


@pytest.mark.asyncio
async def test_coaching_eligibility_threshold_zero_and_nonzero(monkeypatch):
    mock_db = AsyncMock()
    empty_roots = MagicMock()
    empty_roots.scalars.return_value.all.return_value = []
    mock_db.execute.return_value = empty_roots

    # Default threshold 0 -> eligible even with no plans
    monkeypatch.setenv("COACHING_ELIGIBILITY_THRESHOLD", "0")
    assert get_coaching_eligibility_threshold() == 0
    res_zero = await get_my_coaching_eligibility(db=mock_db, user_id="u1")
    assert res_zero.eligible is True
    assert res_zero.threshold == 0

    # Non-zero threshold 5 -> NOT eligible with no plans
    monkeypatch.setenv("COACHING_ELIGIBILITY_THRESHOLD", "5")
    assert get_coaching_eligibility_threshold() == 5
    res_five = await get_my_coaching_eligibility(db=mock_db, user_id="u1")
    assert res_five.eligible is False
    assert res_five.threshold == 5

    # With best plan having 7 adopters >= 5 -> eligible
    roots_res = MagicMock()
    roots_res.scalars.return_value.all.return_value = [10]
    adopters_res = MagicMock()
    adopters_res.first.return_value = (10, 7)
    mock_db.execute.side_effect = [roots_res, adopters_res]
    res_ok = await get_my_coaching_eligibility(db=mock_db, user_id="u1")
    assert res_ok.eligible is True
    assert res_ok.max_unique_adopters == 7
    assert res_ok.best_root_plan_id == 10


@pytest.mark.asyncio
async def test_list_author_public_plans():
    mock_db = AsyncMock()
    count_res = MagicMock()
    count_res.scalar_one.return_value = 1
    rows_res = MagicMock()
    rows_res.all.return_value = [
        SimpleNamespace(
            id=11,
            name="Powerbuilding 12w",
            duration_weeks=12,
            primary_goal="strength",
            intended_experience_level="intermediate",
            unique_adopters=14,
        )
    ]
    mock_db.execute.side_effect = [count_res, rows_res]

    resp = await list_author_public_plans(author_user_id="coach-1", limit=50, offset=0, db=mock_db)
    assert resp.author_user_id == "coach-1"
    assert resp.total == 1
    assert len(resp.plans) == 1
    assert resp.plans[0].name == "Powerbuilding 12w"
    assert resp.plans[0].unique_adopters == 14
