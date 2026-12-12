from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_current_user_id, get_db
from ..models.calendar import CalendarPlan, PlanAdopter
from ..schemas.calendar_plan import (
    AuthorPublicPlanItem,
    AuthorPublicPlansResponse,
    CoachingEligibilityResponse,
    PlanAdoptersListResponse,
    PlanAdoptersStatsResponse,
)

router = APIRouter(prefix="/adoption")


def get_coaching_eligibility_threshold() -> int:
    """Read configurable PlanAdopter threshold from environment (default 0)."""
    raw = (os.getenv("COACHING_ELIGIBILITY_THRESHOLD") or "0").strip()
    try:
        value = int(raw)
    except ValueError:
        value = 0
    return max(0, value)


@router.get("/root-plans/{root_plan_id}/adopters", response_model=PlanAdoptersListResponse)
async def list_root_plan_adopters(
    root_plan_id: int,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
) -> PlanAdoptersListResponse:
    count_stmt = select(func.count()).select_from(PlanAdopter).where(PlanAdopter.root_plan_id == root_plan_id)
    total = int((await db.execute(count_stmt)).scalar_one())

    stmt = (
        select(PlanAdopter.adopter_user_id)
        .where(PlanAdopter.root_plan_id == root_plan_id)
        .order_by(PlanAdopter.created_at.asc())
        .limit(limit)
        .offset(offset)
    )
    adopters = [str(x) for x in (await db.execute(stmt)).scalars().all()]

    return PlanAdoptersListResponse(
        root_plan_id=root_plan_id,
        total=total,
        limit=limit,
        offset=offset,
        adopters=adopters,
    )


@router.get("/root-plans/{root_plan_id}/stats", response_model=PlanAdoptersStatsResponse)
async def get_root_plan_adopters_stats(
    root_plan_id: int,
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
) -> PlanAdoptersStatsResponse:
    stmt = select(func.count()).select_from(PlanAdopter).where(PlanAdopter.root_plan_id == root_plan_id)
    unique_adopters = int((await db.execute(stmt)).scalar_one())
    return PlanAdoptersStatsResponse(root_plan_id=root_plan_id, unique_adopters=unique_adopters)


@router.get("/coaching-eligibility/me", response_model=CoachingEligibilityResponse)
async def get_my_coaching_eligibility(
    db: AsyncSession = Depends(get_db),
    user_id: str = Depends(get_current_user_id),
) -> CoachingEligibilityResponse:
    threshold = get_coaching_eligibility_threshold()

    roots_stmt = select(CalendarPlan.id).where(
        CalendarPlan.user_id == user_id,
        CalendarPlan.id == CalendarPlan.root_plan_id,
    )
    root_ids = [int(x) for x in (await db.execute(roots_stmt)).scalars().all()]

    if not root_ids:
        return CoachingEligibilityResponse(
            eligible=0 >= threshold,
            threshold=threshold,
            max_unique_adopters=0,
            best_root_plan_id=None,
        )

    stmt = (
        select(PlanAdopter.root_plan_id, func.count().label("c"))
        .where(PlanAdopter.root_plan_id.in_(root_ids), PlanAdopter.adopter_user_id != user_id)
        .group_by(PlanAdopter.root_plan_id)
        .order_by(func.count().desc())
        .limit(1)
    )
    row = (await db.execute(stmt)).first()

    if not row:
        return CoachingEligibilityResponse(
            eligible=0 >= threshold,
            threshold=threshold,
            max_unique_adopters=0,
            best_root_plan_id=None,
        )

    best_root_plan_id, max_unique_adopters = int(row[0]), int(row[1])
    return CoachingEligibilityResponse(
        eligible=max_unique_adopters >= threshold,
        threshold=threshold,
        max_unique_adopters=max_unique_adopters,
        best_root_plan_id=best_root_plan_id,
    )


@router.get("/authors/{author_user_id}/public-plans", response_model=AuthorPublicPlansResponse)
async def list_author_public_plans(
    author_user_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> AuthorPublicPlansResponse:
    """List public original plans authored by a coach along with unique adopter counts."""
    base_filter = [
        CalendarPlan.user_id == author_user_id,
        CalendarPlan.id == CalendarPlan.root_plan_id,
        CalendarPlan.is_public.is_(True),
    ]
    total = int((await db.execute(select(func.count()).select_from(CalendarPlan).where(*base_filter))).scalar_one())

    adopter_count = func.count(PlanAdopter.adopter_user_id).label("unique_adopters")
    stmt = (
        select(
            CalendarPlan.id,
            CalendarPlan.name,
            CalendarPlan.duration_weeks,
            CalendarPlan.primary_goal,
            CalendarPlan.intended_experience_level,
            adopter_count,
        )
        .outerjoin(
            PlanAdopter,
            and_(
                PlanAdopter.root_plan_id == CalendarPlan.id,
                PlanAdopter.adopter_user_id != author_user_id,
            ),
        )
        .where(*base_filter)
        .group_by(
            CalendarPlan.id,
            CalendarPlan.name,
            CalendarPlan.duration_weeks,
            CalendarPlan.primary_goal,
            CalendarPlan.intended_experience_level,
        )
        .order_by(adopter_count.desc(), CalendarPlan.id.desc())
        .offset(offset)
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    items = [
        AuthorPublicPlanItem(
            id=int(r.id),
            name=str(r.name),
            duration_weeks=int(r.duration_weeks),
            primary_goal=r.primary_goal,
            intended_experience_level=r.intended_experience_level,
            unique_adopters=int(r.unique_adopters or 0),
        )
        for r in rows
    ]
    return AuthorPublicPlansResponse(author_user_id=author_user_id, plans=items, total=total)
