from __future__ import annotations

import os
from datetime import UTC, datetime

import httpx
import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.entitlements import CoachingEntitlement
from ..models.payments import CoachAthletePayment
from ..models.relationships import CoachAthleteLink
from ..models.reviews import CoachRatingSyncState, CoachReview
from ..schemas.reviews import CoachReviewCreate, CoachReviewListResponse, CoachReviewResponse

logger = structlog.get_logger(__name__)

PAID_ENTITLEMENT_STATUSES: tuple[str, ...] = (
    "active",
    "canceled_at_period_end",
    "grace_period",
    "expired",
)
REVIEWABLE_LINK_STATUSES: tuple[str, ...] = ("active", "ended")


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def _get_link_or_404(db: AsyncSession, link_id: int) -> CoachAthleteLink:
    res = await db.execute(select(CoachAthleteLink).where(CoachAthleteLink.id == link_id))
    link: CoachAthleteLink | None = res.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Link not found")
    return link


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


async def _has_paid_period_for_pair(db: AsyncSession, *, coach_id: str, athlete_id: str) -> bool:
    """Verify review eligibility for (coach_id, athlete_id).

    - Transactional providers (provider != 'off_platform'): eligible immediately after >= 1 paid period.
    - Off-platform links (provider == 'off_platform'): eligible after >= MIN_OFF_PLATFORM_REVIEW_DAYS active days.
    """
    paid_ent_stmt = (
        select(CoachingEntitlement.id)
        .where(
            CoachingEntitlement.coach_id == coach_id,
            CoachingEntitlement.athlete_id == athlete_id,
            CoachingEntitlement.provider != "off_platform",
            CoachingEntitlement.status.in_(PAID_ENTITLEMENT_STATUSES),
            CoachingEntitlement.current_period_start.is_not(None),
        )
        .limit(1)
    )
    if (await db.execute(paid_ent_stmt)).scalar_one_or_none() is not None:
        return True

    legacy_stmt = (
        select(CoachAthletePayment.id)
        .where(
            CoachAthletePayment.coach_id == coach_id,
            CoachAthletePayment.athlete_id == athlete_id,
            CoachAthletePayment.status == "succeeded",
        )
        .limit(1)
    )
    if (await db.execute(legacy_stmt)).scalar_one_or_none() is not None:
        return True

    off_platform_stmt = (
        select(CoachingEntitlement, CoachAthleteLink)
        .join(CoachAthleteLink, CoachAthleteLink.id == CoachingEntitlement.link_id)
        .where(
            CoachingEntitlement.coach_id == coach_id,
            CoachingEntitlement.athlete_id == athlete_id,
            CoachingEntitlement.provider == "off_platform",
            CoachingEntitlement.status.in_(PAID_ENTITLEMENT_STATUSES),
            CoachingEntitlement.current_period_start.is_not(None),
        )
    )
    rows = (await db.execute(off_platform_stmt)).all()
    if not rows:
        return False

    now = _utcnow()
    total_active_seconds = 0.0
    for ent, link in rows:
        start_dt = _as_utc(getattr(link, "activated_at", None)) or _as_utc(ent.current_period_start)
        if start_dt is None:
            continue
        end_dt = _as_utc(link.ended_at) if link.status == "ended" and link.ended_at is not None else now
        if end_dt > start_dt:
            total_active_seconds += (end_dt - start_dt).total_seconds()

    min_days = max(0, int(settings.MIN_OFF_PLATFORM_REVIEW_DAYS))
    return total_active_seconds >= (min_days * 86400)


async def _record_rating_sync_state(db: AsyncSession, coach_id: str, now: datetime) -> CoachRatingSyncState:
    """Recompute aggregates in-transaction and persist pending_sync=True for durable delivery."""
    agg_res = await db.execute(
        select(
            func.count(CoachReview.id).label("count"),
            func.avg(CoachReview.rating).label("avg_rating"),
        ).where(CoachReview.coach_id == coach_id)
    )
    row = agg_res.one()
    review_count = int(row.count or 0)
    average_rating = float(row.avg_rating) if row.avg_rating is not None else None

    state = await db.get(CoachRatingSyncState, coach_id)
    if state is None:
        state = CoachRatingSyncState(
            coach_id=coach_id,
            average_rating=average_rating,
            review_count=review_count,
            pending_sync=True,
            attempts=0,
            last_error=None,
            updated_at=now,
        )
        db.add(state)
    else:
        state.average_rating = average_rating
        state.review_count = review_count
        state.pending_sync = True
        state.updated_at = now
    return state


async def _push_rating_to_accounts(*, coach_id: str, average_rating: float | None, review_count: int) -> None:
    base_url = settings.accounts_service_url.rstrip("/")
    url = f"{base_url}/profile/{coach_id}/coaching"
    headers: dict[str, str] = {}
    internal_secret = (settings.INTERNAL_GATEWAY_SECRET or os.getenv("INTERNAL_GATEWAY_SECRET") or "").strip()
    if internal_secret:
        headers["X-Internal-Secret"] = internal_secret

    payload = {
        "average_rating": average_rating,
        "review_count": review_count,
    }
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=10.0, pool=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.patch(url, json=payload, headers=headers)
    if resp.status_code >= 400:
        raise RuntimeError(f"accounts-service returned HTTP {resp.status_code}: {resp.text[:200]}")


async def sync_coach_rating_to_accounts(db: AsyncSession, coach_id: str) -> bool:
    """Deliver latest rating aggregates for coach_id to accounts-service; preserve pending_sync on failure."""
    state = await db.get(CoachRatingSyncState, coach_id)
    if state is None or not state.pending_sync:
        return True

    now = _utcnow()
    try:
        await _push_rating_to_accounts(
            coach_id=coach_id,
            average_rating=state.average_rating,
            review_count=int(state.review_count or 0),
        )
        state.pending_sync = False
        state.synced_at = now
        state.last_error = None
        state.updated_at = now
        await db.commit()
        return True
    except Exception as exc:
        state.attempts = int(state.attempts or 0) + 1
        state.last_error = str(exc)[:500]
        state.updated_at = now
        await db.commit()
        logger.warning(
            "reviews_rating_sync_failed",
            coach_id=coach_id,
            attempts=state.attempts,
            error=state.last_error,
        )
        return False


async def sync_pending_coach_ratings(db: AsyncSession, *, limit: int = 100) -> dict[str, int]:
    """Reconcile all pending coach rating sync records after accounts-service outages."""
    stmt = (
        select(CoachRatingSyncState.coach_id)
        .where(CoachRatingSyncState.pending_sync.is_(True))
        .order_by(CoachRatingSyncState.updated_at.asc())
        .limit(limit)
    )
    coach_ids = list((await db.execute(stmt)).scalars().all())
    synced = 0
    failed = 0
    for cid in coach_ids:
        ok = await sync_coach_rating_to_accounts(db, str(cid))
        if ok:
            synced += 1
        else:
            failed += 1
    return {"synced": synced, "failed": failed}


async def create_review_for_link(
    db: AsyncSession,
    link_id: int,
    acting_user_id: str,
    payload: CoachReviewCreate,
) -> CoachReview:
    """Create or update the athlete's single review for a coach (requires >= 1 paid period, active or ended link)."""
    link = await _get_link_or_404(db, link_id)
    if link.athlete_id != acting_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the athlete can review this coaching relationship",
        )
    if link.status not in REVIEWABLE_LINK_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reviews are only allowed for active or ended coaching relationships",
        )

    has_paid = await _has_paid_period_for_pair(db, coach_id=str(link.coach_id), athlete_id=acting_user_id)
    if not has_paid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="At least one paid coaching period is required to leave a review",
        )

    now = _utcnow()
    coach_id = str(link.coach_id)
    existing = (
        await db.execute(
            select(CoachReview).where(
                CoachReview.coach_id == coach_id,
                CoachReview.reviewer_id == acting_user_id,
            )
        )
    ).scalar_one_or_none()

    if existing is not None:
        existing.link_id = link_id
        existing.rating = payload.rating
        existing.comment = payload.comment
        existing.updated_at = now
        review = existing
    else:
        review = CoachReview(
            link_id=link_id,
            reviewer_id=acting_user_id,
            coach_id=coach_id,
            rating=payload.rating,
            comment=payload.comment,
            created_at=now,
            updated_at=now,
        )
        db.add(review)

    await db.flush()
    await _record_rating_sync_state(db, coach_id, now)
    await db.commit()
    await db.refresh(review)

    # Best-effort immediate delivery; durable sync state remains pending_sync=True on transient failure
    await sync_coach_rating_to_accounts(db, coach_id)

    logger.info(
        "review_upserted",
        review_id=review.id,
        link_id=link_id,
        reviewer_id=acting_user_id,
        coach_id=coach_id,
        rating=payload.rating,
    )
    return review


async def get_reviews_for_coach(
    db: AsyncSession,
    coach_id: str,
    limit: int = 100,
    offset: int = 0,
) -> CoachReviewListResponse:
    """Get paginated reviews for a coach."""
    count_res = await db.execute(select(func.count(CoachReview.id)).where(CoachReview.coach_id == coach_id))
    total = int(count_res.scalar() or 0)

    res = await db.execute(
        select(CoachReview)
        .where(CoachReview.coach_id == coach_id)
        .order_by(CoachReview.updated_at.desc(), CoachReview.id.desc())
        .limit(limit)
        .offset(offset)
    )
    reviews = res.scalars().all()

    reviewer_ids = [r.reviewer_id for r in reviews]
    reviewer_names: dict[str, str | None] = {}

    if reviewer_ids:
        try:
            base_url = settings.accounts_service_url.rstrip("/")
            timeout = httpx.Timeout(connect=5.0, read=10.0, write=10.0, pool=10.0)
            ids_query = ",".join(reviewer_ids)
            url = f"{base_url}/users?user_ids={ids_query}"
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url)
            if resp.status_code == 200:
                users_data = resp.json()
                if isinstance(users_data, list):
                    for user in users_data:
                        if isinstance(user, dict) and "user_id" in user:
                            reviewer_names[user["user_id"]] = user.get("display_name")
        except Exception as exc:
            logger.warning("reviews_fetch_reviewer_names_failed", coach_id=coach_id, error=str(exc))

    reviews_with_names = [
        CoachReviewResponse(
            id=review.id,
            link_id=review.link_id,
            reviewer_id=review.reviewer_id,
            reviewer_name=reviewer_names.get(review.reviewer_id),
            coach_id=review.coach_id,
            rating=review.rating,
            comment=review.comment,
            created_at=review.created_at,
            updated_at=review.updated_at,
        )
        for review in reviews
    ]

    return CoachReviewListResponse(
        reviews=reviews_with_names,
        total=total,
        limit=limit,
        offset=offset,
    )
