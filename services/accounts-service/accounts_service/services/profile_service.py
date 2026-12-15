from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models import UnitSystem, UserCoachingProfile, UserProfile, UserSettings
from ..schemas import (
    CoachingEligibilityResponse,
    CoachingProfileResponse,
    CoachingRatePlan,
    InternalBillingCoachingResponse,
    InternalBillingProfileResponse,
    ProfileResponse,
    PublicCoachingProfileResponse,
    PublicProfileResponse,
    PublicSettingsProjection,
    SettingsResponse,
)


@dataclass
class ProfileData:
    """Aggregated profile data containing user profile, settings, and coaching info."""

    profile: UserProfile
    settings: UserSettings
    coaching: UserCoachingProfile | None = None
    coaching_eligibility: CoachingEligibilityResponse | None = None


async def _fetch_profile(db: AsyncSession, user_id: str) -> UserProfile | None:
    """Fetch user profile by user ID."""
    return await db.get(UserProfile, user_id)


async def _fetch_settings(db: AsyncSession, user_id: str) -> UserSettings | None:
    """Fetch user settings by user ID."""
    return await db.get(UserSettings, user_id)


async def _fetch_coaching_profile(db: AsyncSession, user_id: str) -> UserCoachingProfile | None:
    """Fetch coaching profile by user ID."""
    return await db.get(UserCoachingProfile, user_id)


async def ensure_profile_and_settings(db: AsyncSession, user_id: str) -> ProfileData:
    """Ensure user profile and settings exist in database; create defaults if missing."""
    if not user_id or user_id.startswith("deleted:"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User profile not found")

    profile = await _fetch_profile(db, user_id)
    settings = await _fetch_settings(db, user_id)

    if profile is not None and getattr(profile, "deleted_at", None) is not None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Account deleted")

    created = False
    if profile is None:
        profile = UserProfile(user_id=user_id, display_name=user_id)
        db.add(profile)
        created = True
    if settings is None:
        settings = UserSettings(user_id=user_id)
        db.add(settings)
        created = True
    if created:
        await db.commit()
        await db.refresh(profile)
        await db.refresh(settings)

    coaching = await _fetch_coaching_profile(db, user_id)
    return ProfileData(profile=profile, settings=settings, coaching=coaching)


async def ensure_coaching_profile(db: AsyncSession, user_id: str) -> UserCoachingProfile:
    """Ensure coaching profile exists for given user ID, raising 404 if profile does not exist."""
    profile = await _fetch_profile(db, user_id)
    if profile is None or getattr(profile, "deleted_at", None) is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User profile not found")

    coaching = await _fetch_coaching_profile(db, user_id)
    if coaching is None:
        coaching = UserCoachingProfile(user_id=user_id)
        db.add(coaching)
        await db.flush()
    return coaching


def build_profile_response(data: ProfileData) -> ProfileResponse:
    """Convert ProfileData domain object into API ProfileResponse schema."""
    return ProfileResponse(
        user_id=data.profile.user_id,
        display_name=data.profile.display_name,
        bio=data.profile.bio,
        photo_url=data.profile.photo_url,
        bodyweight_kg=data.profile.bodyweight_kg,
        height_cm=data.profile.height_cm,
        age=data.profile.age,
        sex=data.profile.sex,
        training_experience_years=data.profile.training_experience_years,
        training_experience_level=data.profile.training_experience_level,
        primary_default_goal=data.profile.primary_default_goal,
        training_environment=data.profile.training_environment,
        weekly_gain_coef=data.profile.weekly_gain_coef,
        last_active_at=data.profile.last_active_at,
        is_public=data.profile.is_public,
        created_at=data.profile.created_at,
        updated_at=data.profile.updated_at,
        settings=SettingsResponse(
            unit_system=data.settings.unit_system.value,
            locale=data.settings.locale,
            timezone=data.settings.timezone,
            notifications_enabled=data.settings.notifications_enabled,
            training_data_public=bool(
                True
                if getattr(data.settings, "training_data_public", None) is None
                else data.settings.training_data_public
            ),
            created_at=data.settings.created_at,
            updated_at=data.settings.updated_at,
        ),
        coaching=build_coaching_response(
            data.coaching,
            is_public=bool(data.profile.is_public),
            is_deleted=getattr(data.profile, "deleted_at", None) is not None,
        ),
        coaching_eligibility=data.coaching_eligibility,
    )


def normalize_tags(values: list[str]) -> list[str]:
    """Trim, lowercase, and deduplicate tag lists while preserving order."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in values:
        item = (raw or "").strip().lower()
        if item and item not in seen:
            seen.add(item)
            normalized.append(item)
    return normalized


async def get_existing_profile_data(db: AsyncSession, user_id: str) -> ProfileData:
    """Read an existing user profile without auto-creating missing rows."""
    if not user_id or user_id.startswith("deleted:"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User profile not found")

    profile = await _fetch_profile(db, user_id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User profile not found")
    if getattr(profile, "deleted_at", None) is not None:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Account deleted")

    settings = await _fetch_settings(db, user_id)
    if settings is None:
        settings = UserSettings(user_id=user_id, training_data_public=True)
    coaching = await _fetch_coaching_profile(db, user_id)
    return ProfileData(profile=profile, settings=settings, coaching=coaching)


def _build_coach_share_url(
    entity: UserCoachingProfile | None,
    *,
    is_public: bool,
    is_deleted: bool = False,
) -> str | None:
    if entity is None or is_deleted or not is_public or not bool(entity.enabled):
        return None
    base = (settings.PUBLIC_APP_BASE_URL or "").strip().rstrip("/")
    if not base:
        return None
    return f"{base}/coaches/{entity.user_id}"


def build_public_coaching_response(
    entity: UserCoachingProfile | None,
    *,
    is_public: bool = True,
    is_deleted: bool = False,
) -> PublicCoachingProfileResponse | None:
    if entity is None:
        return None
    rate_plan = None
    if entity.rate_amount_minor is not None:
        rate_plan = CoachingRatePlan(amount_minor=entity.rate_amount_minor)
    return PublicCoachingProfileResponse(
        enabled=bool(entity.enabled),
        tagline=entity.tagline,
        description=entity.description,
        specializations=list(entity.specializations or []),
        languages=list(entity.languages or []),
        rate_plan=rate_plan,
        rate_currency="USD",
        billing_ready=bool(entity.enabled) or bool(entity.stripe_connect_account_id),
        share_url=_build_coach_share_url(entity, is_public=is_public, is_deleted=is_deleted),
        average_rating=entity.average_rating,
        review_count=int(entity.review_count or 0),
        created_at=entity.created_at,
        updated_at=entity.updated_at,
    )


def build_public_profile_response(data: ProfileData) -> PublicProfileResponse:
    """Convert ProfileData into a public projection without private fields or payout IDs."""
    training_public = bool(
        True if getattr(data.settings, "training_data_public", None) is None else data.settings.training_data_public
    )
    return PublicProfileResponse(
        user_id=data.profile.user_id,
        display_name=data.profile.display_name,
        bio=data.profile.bio,
        photo_url=data.profile.photo_url,
        is_public=data.profile.is_public,
        last_active_at=data.profile.last_active_at,
        created_at=data.profile.created_at,
        settings=PublicSettingsProjection(training_data_public=training_public),
        coaching=build_public_coaching_response(
            data.coaching,
            is_public=bool(data.profile.is_public),
            is_deleted=getattr(data.profile, "deleted_at", None) is not None,
        ),
    )


def build_internal_billing_response(data: ProfileData) -> InternalBillingProfileResponse:
    coaching = None
    if data.coaching is not None:
        rate_plan = (
            CoachingRatePlan(amount_minor=data.coaching.rate_amount_minor)
            if data.coaching.rate_amount_minor is not None
            else None
        )
        coaching = InternalBillingCoachingResponse(
            enabled=bool(data.coaching.enabled),
            rate_plan=rate_plan,
            rate_currency="USD",
            stripe_connect_account_id=data.coaching.stripe_connect_account_id,
        )
    return InternalBillingProfileResponse(
        user_id=data.profile.user_id,
        is_public=bool(data.profile.is_public),
        coaching=coaching,
    )


def build_coaching_response(
    entity: UserCoachingProfile | None,
    *,
    is_public: bool = True,
    is_deleted: bool = False,
) -> CoachingProfileResponse | None:
    """Convert UserCoachingProfile entity into CoachingProfileResponse schema."""
    if entity is None:
        return None

    rate_plan = None
    if entity.rate_amount_minor is not None:
        rate_plan = CoachingRatePlan(amount_minor=entity.rate_amount_minor)

    return CoachingProfileResponse(
        enabled=bool(entity.enabled),
        tagline=entity.tagline,
        description=entity.description,
        specializations=list(entity.specializations or []),
        languages=list(entity.languages or []),
        rate_plan=rate_plan,
        rate_currency="USD",
        billing_ready=bool(entity.enabled) or bool(entity.stripe_connect_account_id),
        share_url=_build_coach_share_url(entity, is_public=is_public, is_deleted=is_deleted),
        average_rating=entity.average_rating,
        review_count=int(entity.review_count or 0),
        stripe_connect_account_id=entity.stripe_connect_account_id,
        created_at=entity.created_at,
        updated_at=entity.updated_at,
    )


def parse_unit_system(raw: str | None) -> UnitSystem | None:
    """Parse and validate raw unit system string into UnitSystem enum."""
    if raw is None:
        return None
    try:
        return UnitSystem(raw.lower().strip())
    except (ValueError, AttributeError) as exc:
        allowed = ", ".join(u.value for u in UnitSystem)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"unit_system must be one of: {allowed}",
        ) from exc
