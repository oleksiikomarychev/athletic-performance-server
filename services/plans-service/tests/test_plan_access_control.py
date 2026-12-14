"""Regression tests for BOLA access control in plans-service (CalendarPlan & Mesocycle)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from plans_service.dependencies import get_current_user_id, get_db
from plans_service.models.calendar import (
    AppliedCalendarPlan,
    Base,
    CalendarPlan,
    Mesocycle,
    Microcycle,
    PlanAdopter,
    PlanExercise,
    PlanSet,
    PlanWorkout,
)
from plans_service.routers.applied_calendar_plans import router as applied_plans_router
from plans_service.routers.calendar_plans import router as calendar_plans_router
from plans_service.schemas.calendar_plan import ApplyPlanComputeSettings
from plans_service.services.applied_calendar_plan_service import AppliedCalendarPlanService
from plans_service.services.calendar_plan_service import CalendarPlanService

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        yield session
    await engine.dispose()


async def _seed_plan_with_structure(
    db: AsyncSession,
    *,
    plan_id: int,
    user_id: str,
    is_public: bool,
    name: str,
    root_plan_id: int | None = None,
) -> tuple[CalendarPlan, Mesocycle]:
    plan = CalendarPlan(
        id=plan_id,
        name=name,
        duration_weeks=4,
        is_active=True,
        is_public=is_public,
        user_id=user_id,
        root_plan_id=root_plan_id if root_plan_id is not None else plan_id,
    )
    db.add(plan)
    await db.flush()

    meso = Mesocycle(
        calendar_plan_id=plan.id,
        name=f"{name} Meso",
        order_index=0,
        duration_weeks=4,
    )
    db.add(meso)
    await db.flush()

    micro = Microcycle(
        mesocycle_id=meso.id,
        name="Week 1",
        order_index=0,
        days_count=7,
    )
    db.add(micro)
    await db.flush()

    workout = PlanWorkout(
        microcycle_id=micro.id,
        day_label="Day 1",
        order_index=0,
    )
    db.add(workout)
    await db.flush()

    exercise = PlanExercise(
        plan_workout_id=workout.id,
        exercise_definition_id=101,
        exercise_name="Squat",
        order_index=0,
    )
    db.add(exercise)
    await db.flush()

    plan_set = PlanSet(
        plan_exercise_id=exercise.id,
        order_index=0,
        intensity=80,
        effort=8,
        volume=5,
    )
    db.add(plan_set)
    await db.commit()
    return plan, meso


async def test_apply_plan_denies_foreign_private_plan_via_http(db_session: AsyncSession):
    private_plan, _ = await _seed_plan_with_structure(
        db_session,
        plan_id=10,
        user_id="user-b",
        is_public=False,
        name="User B Secret Plan",
    )

    app = FastAPI()
    app.include_router(applied_plans_router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user_id] = lambda: "user-a"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(
            f"/applied-plans/apply/{private_plan.id}",
            params={"user_max_ids": "1"},
            json={"compute_weights": False, "rounding_step": 2.5, "generate_workouts": False},
        )

    assert response.status_code in (403, 404)
    applied_rows = (await db_session.execute(select(AppliedCalendarPlan))).scalars().all()
    adopter_rows = (await db_session.execute(select(PlanAdopter))).scalars().all()
    assert applied_rows == []
    assert adopter_rows == []


async def test_generate_workouts_denies_foreign_private_plan_via_http(db_session: AsyncSession):
    private_plan, _ = await _seed_plan_with_structure(
        db_session,
        plan_id=20,
        user_id="user-b",
        is_public=False,
        name="User B Secret Workouts Plan",
    )

    app = FastAPI()
    app.include_router(calendar_plans_router)
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user_id] = lambda: "user-a"

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(f"/calendar-plans/{private_plan.id}/workouts")

    assert response.status_code in (403, 404)
    assert "Squat" not in response.text
    assert "User B Secret Workouts Plan" not in response.text


async def test_inject_mesocycle_denies_foreign_private_mesocycle(db_session: AsyncSession):
    own_plan, own_meso = await _seed_plan_with_structure(
        db_session,
        plan_id=30,
        user_id="user-a",
        is_public=False,
        name="User A Plan",
    )
    _, foreign_private_meso = await _seed_plan_with_structure(
        db_session,
        plan_id=31,
        user_id="user-b",
        is_public=False,
        name="User B Private Plan",
    )
    _, foreign_public_meso = await _seed_plan_with_structure(
        db_session,
        plan_id=32,
        user_id="user-b",
        is_public=True,
        name="User B Public Plan",
    )

    applied = AppliedCalendarPlan(
        calendar_plan_id=own_plan.id,
        user_id="user-a",
        is_active=True,
        status="active",
        start_date=datetime.now(UTC).replace(tzinfo=None),
    )
    db_session.add(applied)
    await db_session.commit()

    service = AppliedCalendarPlanService(db_session, "user-a")

    # Foreign private mesocycle must not be readable or injectable.
    assert await service._build_workouts_from_existing_mesocycle(foreign_private_meso.id) == []

    with patch.object(service, "_generate_workouts_via_rpc", new=AsyncMock()) as rpc_mock:
        inject_result = await service.inject_mesocycle_into_applied_plan(
            applied.id,
            mode="by_Existing",
            source_mesocycle_id=foreign_private_meso.id,
        )
    assert inject_result["applied"] is False
    assert inject_result["reason"] == "empty_schedule"
    rpc_mock.assert_not_awaited()

    # Own private mesocycle and foreign public mesocycle remain accessible.
    own_workouts = await service._build_workouts_from_existing_mesocycle(own_meso.id)
    public_workouts = await service._build_workouts_from_existing_mesocycle(foreign_public_meso.id)
    assert len(own_workouts) == 1
    assert len(public_workouts) == 1


@pytest.mark.parametrize(
    ("plan_id", "owner_id", "is_public"),
    [
        (40, "user-a", False),  # own private plan
        (41, "user-b", True),  # foreign public plan
    ],
)
async def test_apply_plan_allows_own_and_public_plans(
    db_session: AsyncSession,
    plan_id: int,
    owner_id: str,
    is_public: bool,
):
    plan, _ = await _seed_plan_with_structure(
        db_session,
        plan_id=plan_id,
        user_id=owner_id,
        is_public=is_public,
        name=f"Plan {plan_id}",
    )

    service = AppliedCalendarPlanService(db_session, "user-a")
    compute = ApplyPlanComputeSettings(compute_weights=False, rounding_step=2.5, generate_workouts=False)

    with (
        patch.object(service, "_lock_and_check_active_plan", new=AsyncMock()),
        patch.object(service, "_fetch_user_maxes_by_ids", new=AsyncMock(return_value=[])),
        patch.object(service, "_fetch_user_maxes", new=AsyncMock(return_value=[])),
        patch.object(service, "_ensure_exercises_present", new=AsyncMock()),
        patch.object(service, "_fetch_exercise_metadata", new=AsyncMock(return_value={})),
        patch("plans_service.services.applied_calendar_plan_service.insert", sqlite_insert),
    ):
        response = await service.apply_plan(plan.id, compute, [], replace_active=True)

    assert response.calendar_plan_id == plan.id
    assert response.is_active is True

    applied_rows = (
        (
            await db_session.execute(
                select(AppliedCalendarPlan).where(
                    AppliedCalendarPlan.user_id == "user-a",
                    AppliedCalendarPlan.calendar_plan_id == plan.id,
                )
            )
        )
        .scalars()
        .all()
    )
    adopter_rows = (
        (
            await db_session.execute(
                select(PlanAdopter).where(
                    PlanAdopter.adopter_user_id == "user-a",
                    PlanAdopter.root_plan_id == plan.id,
                )
            )
        )
        .scalars()
        .all()
    )
    assert len(applied_rows) == 1
    assert len(adopter_rows) == 1


@pytest.mark.parametrize(
    ("plan_id", "owner_id", "is_public"),
    [
        (50, "user-a", False),  # own private plan
        (51, "user-b", True),  # foreign public plan
    ],
)
async def test_generate_workouts_allows_own_and_public_plans(
    db_session: AsyncSession,
    plan_id: int,
    owner_id: str,
    is_public: bool,
):
    # Create a root plan first so variant root_plan_id != plan.id avoids unrelated lazy-load on CalendarPlan.variants
    await _seed_plan_with_structure(
        db_session,
        plan_id=plan_id * 10,
        user_id=owner_id,
        is_public=is_public,
        name=f"Root {plan_id}",
    )
    variant, _ = await _seed_plan_with_structure(
        db_session,
        plan_id=plan_id,
        user_id=owner_id,
        is_public=is_public,
        name=f"Plan {plan_id}",
        root_plan_id=plan_id * 10,
    )

    workouts = await CalendarPlanService.generate_workouts(db_session, variant.id, "user-a")
    assert len(workouts) == 1
    assert workouts[0]["workout"]["exercises"][0]["exercise_name"] == "Squat"
