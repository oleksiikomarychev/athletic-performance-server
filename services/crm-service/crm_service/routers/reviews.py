from __future__ import annotations

import os

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..dependencies import get_current_user_id, get_db
from ..schemas.reviews import CoachReviewCreate, CoachReviewListResponse, CoachReviewResponse
from ..services.reviews_service import create_review_for_link, get_reviews_for_coach, sync_pending_coach_ratings

router = APIRouter(prefix="/crm/reviews", tags=["crm-reviews"])
internal_reviews_router = APIRouter(prefix="/internal/reviews", tags=["internal-reviews"])


@router.post("/links/{link_id}/reviews", response_model=CoachReviewResponse)
@router.put("/links/{link_id}/reviews", response_model=CoachReviewResponse)
async def create_review(
    link_id: int,
    payload: CoachReviewCreate,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> CoachReviewResponse:
    review = await create_review_for_link(
        db=db,
        link_id=link_id,
        acting_user_id=user_id,
        payload=payload,
    )
    return CoachReviewResponse.model_validate(review)


@router.get("/coaches/{coach_id}/reviews", response_model=CoachReviewListResponse)
async def list_coach_reviews(
    coach_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> CoachReviewListResponse:
    return await get_reviews_for_coach(
        db=db,
        coach_id=coach_id,
        limit=limit,
        offset=offset,
    )


@internal_reviews_router.post("/sync-pending")
async def trigger_sync_pending_ratings(
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
) -> dict[str, int]:
    """Internal endpoint to trigger pending coach rating aggregate reconciliation."""
    expected_secret = (settings.INTERNAL_GATEWAY_SECRET or os.getenv("INTERNAL_GATEWAY_SECRET") or "").strip()
    if not expected_secret or x_internal_secret != expected_secret:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return await sync_pending_coach_ratings(db, limit=limit)
