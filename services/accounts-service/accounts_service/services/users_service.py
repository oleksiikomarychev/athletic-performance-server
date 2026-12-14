from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from ..models import UserCoachingProfile, UserProfile
from ..schemas import CoachCatalogItem, CoachCatalogResponse, FacetItem

BAYESIAN_PRIOR_MEAN = 4.2
BAYESIAN_PRIOR_WEIGHT = 5.0
FRESHNESS_WINDOW_DAYS = 14.0
FRESHNESS_MAX_BONUS = 0.3
NEWCOMER_BOOST = 0.15


def compute_bayesian_rating(
    average_rating: float | None,
    review_count: int | None,
    *,
    prior_mean: float = BAYESIAN_PRIOR_MEAN,
    prior_weight: float = BAYESIAN_PRIOR_WEIGHT,
) -> float:
    """Compute smoothed Bayesian rating so a single 5.0 review cannot outrank 20x 4.9."""
    v = max(0, int(review_count or 0))
    r = float(average_rating) if (average_rating is not None and v > 0) else 0.0
    return (v * r + prior_weight * prior_mean) / (v + prior_weight)


def compute_recommended_score(profile: UserProfile, *, now: datetime | None = None) -> float:
    """Composite recommended score: Bayesian rating + activity freshness + newcomer boost."""
    current = now or datetime.now(UTC)
    coaching = profile.coaching
    v = int(coaching.review_count or 0) if coaching else 0
    r = coaching.average_rating if coaching else None
    score = compute_bayesian_rating(r, v)

    last_active = profile.last_active_at
    if last_active is not None:
        if last_active.tzinfo is None:
            last_active = last_active.replace(tzinfo=UTC)
        age_days = max(0.0, (current - last_active).total_seconds() / 86400.0)
        if age_days <= FRESHNESS_WINDOW_DAYS:
            score += FRESHNESS_MAX_BONUS * (1.0 - age_days / FRESHNESS_WINDOW_DAYS)

    if v == 0:
        score += NEWCOMER_BOOST

    return score


async def list_users(
    db: AsyncSession,
    *,
    coach: bool = False,
    limit: int = 100,
    offset: int = 0,
    specializations: list[str] | None = None,
    languages: list[str] | None = None,
    min_rate: int | None = None,
    max_rate: int | None = None,
    sort_by: str | None = None,
) -> list[UserProfile]:
    """List public user profiles with optional coach filters, sorting, and pagination."""
    stmt = (
        select(UserProfile)
        .options(joinedload(UserProfile.coaching))
        .where(UserProfile.deleted_at.is_(None), UserProfile.is_public.is_(True))
    )

    coaching_conditions = []

    if coach:
        coaching_conditions.append(UserCoachingProfile.enabled.is_(True))
        coaching_conditions.append(UserCoachingProfile.stripe_connect_account_id.is_not(None))
        coaching_conditions.append(UserCoachingProfile.stripe_connect_account_id != "")

    if specializations:
        norm_specs = [s.strip().lower() for s in specializations if s and s.strip()]
        if norm_specs:
            coaching_conditions.append(UserCoachingProfile.specializations.contains(norm_specs))

    if languages:
        norm_langs = [s.strip().lower() for s in languages if s and s.strip()]
        if norm_langs:
            coaching_conditions.append(UserCoachingProfile.languages.contains(norm_langs))

    if min_rate is not None:
        coaching_conditions.append(UserCoachingProfile.rate_amount_minor >= min_rate)

    if max_rate is not None:
        coaching_conditions.append(UserCoachingProfile.rate_amount_minor <= max_rate)

    coaching_joined = False
    if coaching_conditions:
        stmt = stmt.join(UserCoachingProfile).where(and_(*coaching_conditions))
        coaching_joined = True

    if sort_by == "rating":
        if not coaching_joined:
            stmt = stmt.join(UserCoachingProfile)
        stmt = stmt.order_by(UserCoachingProfile.average_rating.desc().nulls_last())
    elif sort_by == "last_active":
        stmt = stmt.order_by(UserProfile.last_active_at.desc().nulls_last())
    else:
        stmt = stmt.order_by(UserProfile.created_at.desc())

    stmt = stmt.offset(offset).limit(limit)
    result = await db.execute(stmt)
    return list(result.scalars().unique().all())


async def search_coaches_catalog(
    db: AsyncSession,
    *,
    q: str = "",
    specializations: list[str] | None = None,
    languages: list[str] | None = None,
    min_rate: int | None = None,
    max_rate: int | None = None,
    sort_by: str = "recommended",
    limit: int = 30,
    offset: int = 0,
    now: datetime | None = None,
) -> CoachCatalogResponse:
    """Search listed coaches with text query, case-insensitive facets, price filter, and Bayesian ranking."""
    conditions = [
        UserProfile.deleted_at.is_(None),
        UserProfile.is_public.is_(True),
        UserCoachingProfile.enabled.is_(True),
        UserCoachingProfile.rate_amount_minor.is_not(None),
        UserCoachingProfile.rate_amount_minor > 0,
        UserCoachingProfile.stripe_connect_account_id.is_not(None),
        UserCoachingProfile.stripe_connect_account_id != "",
    ]

    q_clean = (q or "").strip()
    if q_clean:
        escaped = q_clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        conditions.append(
            or_(
                UserProfile.display_name.ilike(pattern, escape="\\"),
                UserCoachingProfile.tagline.ilike(pattern, escape="\\"),
                UserCoachingProfile.description.ilike(pattern, escape="\\"),
            )
        )

    if min_rate is not None:
        conditions.append(UserCoachingProfile.rate_amount_minor >= min_rate)
    if max_rate is not None:
        conditions.append(UserCoachingProfile.rate_amount_minor <= max_rate)

    stmt = (
        select(UserProfile).join(UserCoachingProfile).options(joinedload(UserProfile.coaching)).where(and_(*conditions))
    )
    rows = list((await db.execute(stmt)).scalars().unique().all())

    req_specs = {s.strip().lower() for s in (specializations or []) if s and s.strip()}
    req_langs = {s.strip().lower() for s in (languages or []) if s and s.strip()}

    def _row_specs(u: UserProfile) -> set[str]:
        return {str(s).strip().lower() for s in ((u.coaching.specializations if u.coaching else None) or []) if s}

    def _row_langs(u: UserProfile) -> set[str]:
        return {str(s).strip().lower() for s in ((u.coaching.languages if u.coaching else None) or []) if s}

    # Disjunctive facets: ignore this facet's own filter so alternatives remain selectable
    spec_counts: Counter[str] = Counter()
    lang_counts: Counter[str] = Counter()
    filtered: list[UserProfile] = []

    for u in rows:
        u_specs = _row_specs(u)
        u_langs = _row_langs(u)
        matches_specs = not req_specs or bool(u_specs & req_specs)
        matches_langs = not req_langs or bool(u_langs & req_langs)
        if matches_langs:
            for s in u_specs:
                spec_counts[s] += 1
        if matches_specs:
            for lang in u_langs:
                lang_counts[lang] += 1
        if matches_specs and matches_langs:
            filtered.append(u)

    current = now or datetime.now(UTC)
    if sort_by == "rating":
        filtered.sort(
            key=lambda u: (
                compute_bayesian_rating(
                    u.coaching.average_rating if u.coaching else None,
                    u.coaching.review_count if u.coaching else 0,
                ),
                int(u.coaching.review_count or 0) if u.coaching else 0,
                u.user_id,
            ),
            reverse=True,
        )
    elif sort_by == "price_asc":
        filtered.sort(key=lambda u: (int(u.coaching.rate_amount_minor or 0) if u.coaching else 0, u.user_id))
    elif sort_by == "price_desc":
        filtered.sort(
            key=lambda u: (int(u.coaching.rate_amount_minor or 0) if u.coaching else 0, u.user_id),
            reverse=True,
        )
    elif sort_by == "last_active":
        min_dt = datetime.min.replace(tzinfo=UTC)
        filtered.sort(
            key=lambda u: (
                (
                    u.last_active_at.replace(tzinfo=UTC)
                    if u.last_active_at and u.last_active_at.tzinfo is None
                    else u.last_active_at
                )
                or min_dt,
                u.user_id,
            ),
            reverse=True,
        )
    else:  # recommended (default)
        filtered.sort(
            key=lambda u: (compute_recommended_score(u, now=current), u.user_id),
            reverse=True,
        )

    total = len(filtered)
    page = filtered[offset : offset + limit]
    items = [
        CoachCatalogItem(
            user_id=str(u.user_id),
            display_name=u.display_name,
            photo_url=u.photo_url,
            tagline=u.coaching.tagline if u.coaching else None,
            specializations=list(u.coaching.specializations or []) if u.coaching else [],
            languages=list(u.coaching.languages or []) if u.coaching else [],
            rate_amount_minor=int(u.coaching.rate_amount_minor or 0) if u.coaching else 0,
            rate_currency="USD",
            billing_ready=bool(u.coaching.stripe_connect_account_id) if u.coaching else False,
            average_rating=u.coaching.average_rating if u.coaching else None,
            review_count=int(u.coaching.review_count or 0) if u.coaching else 0,
            last_active_at=u.last_active_at,
        )
        for u in page
    ]
    facets = {
        "specializations": [FacetItem(value=k, count=v) for k, v in sorted(spec_counts.items())],
        "languages": [FacetItem(value=k, count=v) for k, v in sorted(lang_counts.items())],
    }
    return CoachCatalogResponse(items=items, total=total, offset=offset, limit=limit, facets=facets)


async def get_users_by_ids(
    db: AsyncSession,
    user_ids: list[str],
    *,
    include_deleted: bool = True,
) -> list[UserProfile]:
    """Get users by their IDs (Firebase UIDs or user IDs)."""
    if not user_ids:
        return []

    stmt = select(UserProfile).options(joinedload(UserProfile.coaching)).where(UserProfile.user_id.in_(user_ids))
    if not include_deleted:
        stmt = stmt.where(UserProfile.deleted_at.is_(None))

    result = await db.execute(stmt)
    return list(result.scalars().unique().all())
