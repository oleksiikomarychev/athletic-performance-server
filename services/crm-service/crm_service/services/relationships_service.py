from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.entitlements import CoachingEntitlement
from ..models.relationships import (
    CoachAthleteEvent,
    CoachAthleteLink,
    CoachAthleteLinkTag,
    CoachAthleteNote,
    CoachAthleteTag,
)
from ..schemas.relationships import (
    CoachAthleteLinkCreate,
    CoachAthleteLinkResponse,
    CoachAthleteLinkStatusUpdate,
    CoachAthleteNoteCreate,
    CoachAthleteNoteResponse,
    CoachAthleteNoteUpdate,
    CoachAthleteStatus,
    CoachAthleteTagAssignRequest,
    CoachAthleteTagCreate,
    CoachAthleteTagResponse,
    CoachAthleteTagUpdate,
)

logger = structlog.get_logger(__name__)
MESSAGING_GATEWAY_URL = (settings.MESSAGING_GATEWAY_URL or "http://gateway:8000/api/v1/messaging").rstrip("/")
INTERNAL_GATEWAY_SECRET = (settings.INTERNAL_GATEWAY_SECRET or "").strip()

LIVE_LINK_STATUSES: tuple[str, ...] = (
    CoachAthleteStatus.pending.value,
    CoachAthleteStatus.accepted.value,
    CoachAthleteStatus.active.value,
)
ENTITLED_STATUSES: tuple[str, ...] = ("active", "canceled_at_period_end", "grace_period")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _effective_entitlement_end(ent: CoachingEntitlement) -> datetime | None:
    if ent.status == "grace_period":
        return _as_utc(ent.grace_until)
    return _as_utc(ent.current_period_end)


async def expire_stale_links(
    db: AsyncSession,
    *,
    athlete_id: str | None = None,
    coach_id: str | None = None,
    link_id: int | None = None,
    now: datetime | None = None,
) -> int:
    """Lazily or periodically transition expired pending/accepted links and expired active subscriptions."""
    current = _as_utc(now) or _utcnow()
    changed = 0

    # 1. Expire pending/accepted links past expires_at
    ttl_stmt = select(CoachAthleteLink).where(
        CoachAthleteLink.status.in_([CoachAthleteStatus.pending.value, CoachAthleteStatus.accepted.value]),
        CoachAthleteLink.expires_at.isnot(None),
        CoachAthleteLink.expires_at <= current,
    )
    if athlete_id is not None:
        ttl_stmt = ttl_stmt.where(CoachAthleteLink.athlete_id == athlete_id)
    if coach_id is not None:
        ttl_stmt = ttl_stmt.where(CoachAthleteLink.coach_id == coach_id)
    if link_id is not None:
        ttl_stmt = ttl_stmt.where(CoachAthleteLink.id == link_id)

    ttl_res = await db.execute(ttl_stmt)
    for link in ttl_res.scalars().all():
        old_status = link.status
        link.status = CoachAthleteStatus.expired.value
        link.ended_at = current
        link.ended_reason = "ttl_expired"
        link.expires_at = None
        _log_coach_athlete_event(
            db=db,
            link_id=link.id,
            actor_id=None,
            event_type="status_changed",
            payload={"from_status": old_status, "to_status": link.status, "ended_reason": link.ended_reason},
        )
        changed += 1

    # 2. Expire active links whose latest entitlement period/grace has ended
    active_stmt = select(CoachAthleteLink).where(CoachAthleteLink.status == CoachAthleteStatus.active.value)
    if athlete_id is not None:
        active_stmt = active_stmt.where(CoachAthleteLink.athlete_id == athlete_id)
    if coach_id is not None:
        active_stmt = active_stmt.where(CoachAthleteLink.coach_id == coach_id)
    if link_id is not None:
        active_stmt = active_stmt.where(CoachAthleteLink.id == link_id)

    active_res = await db.execute(active_stmt)
    active_links = list(active_res.scalars().all())
    for link in active_links:
        ent_stmt = (
            select(CoachingEntitlement)
            .where(CoachingEntitlement.link_id == link.id)
            .order_by(CoachingEntitlement.created_at.desc(), CoachingEntitlement.id.desc())
            .limit(1)
        )
        ent = (await db.execute(ent_stmt)).scalar_one_or_none()
        if ent is None:
            continue
        if ent.status in ENTITLED_STATUSES:
            eff_end = _effective_entitlement_end(ent)
            if eff_end is not None and eff_end <= current:
                ent.status = "expired"
                ent.updated_at = current
                old_status = link.status
                link.status = CoachAthleteStatus.ended.value
                link.ended_at = current
                link.ended_reason = "subscription_expired"
                _log_coach_athlete_event(
                    db=db,
                    link_id=link.id,
                    actor_id=None,
                    event_type="status_changed",
                    payload={"from_status": old_status, "to_status": link.status, "ended_reason": link.ended_reason},
                )
                changed += 1
        elif ent.status in ("expired", "revoked"):
            old_status = link.status
            link.status = CoachAthleteStatus.ended.value
            link.ended_at = current
            link.ended_reason = "subscription_revoked" if ent.status == "revoked" else "subscription_expired"
            _log_coach_athlete_event(
                db=db,
                link_id=link.id,
                actor_id=None,
                event_type="status_changed",
                payload={"from_status": old_status, "to_status": link.status, "ended_reason": link.ended_reason},
            )
            changed += 1

    if changed:
        await db.commit()
    return changed


def _log_coach_athlete_event(
    db: AsyncSession,
    link_id: int,
    actor_id: str | None,
    event_type: str,
    payload: dict | None = None,
) -> None:
    event = CoachAthleteEvent(
        link_id=link_id,
        actor_id=actor_id,
        type=event_type,
        payload=payload or {},
    )
    db.add(event)


async def _get_link_or_404(db: AsyncSession, link_id: int) -> CoachAthleteLink:
    res = await db.execute(select(CoachAthleteLink).where(CoachAthleteLink.id == link_id))
    link: CoachAthleteLink | None = res.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Link not found")
    return link


async def _get_tag_or_404(db: AsyncSession, tag_id: int) -> CoachAthleteTag:
    res = await db.execute(select(CoachAthleteTag).where(CoachAthleteTag.id == tag_id))
    tag: CoachAthleteTag | None = res.scalar_one_or_none()
    if not tag:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tag not found")
    return tag


async def _fetch_coach_profile(coach_id: str) -> dict:
    base_url = settings.accounts_service_url.rstrip("/")
    url = f"{base_url}/profile/{coach_id}"
    timeout = httpx.Timeout(connect=5.0, read=10.0, write=10.0, pool=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            resp = await client.get(url)
        except httpx.RequestError as exc:  # pragma: no cover - network errors
            logger.warning("relationships_fetch_coach_profile_failed", coach_id=coach_id, error=str(exc))
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Failed to fetch coach profile",
            ) from exc
    if resp.status_code == 404:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coach profile not found")
    if resp.status_code >= 400:
        logger.warning(
            "relationships_fetch_coach_profile_bad_status",
            coach_id=coach_id,
            status_code=resp.status_code,
            body=resp.text[:200],
        )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to fetch coach profile")
    try:
        return resp.json()
    except Exception as exc:
        logger.warning("relationships_fetch_coach_profile_invalid_json", coach_id=coach_id, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Invalid coach profile response",
        ) from exc


async def create_link(
    db: AsyncSession,
    coach_id: str,
    payload: CoachAthleteLinkCreate,
) -> CoachAthleteLinkResponse:
    """Create a coaching request initiated strictly by the athlete (1:N cardinality)."""
    acting_user_id = coach_id

    if not payload.coach_id and not payload.athlete_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="coach_id must be provided",
        )

    if not payload.coach_id and payload.athlete_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only athlete can initiate a coaching request",
        )

    if payload.athlete_id and payload.athlete_id != acting_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only athlete can initiate a coaching request for themselves",
        )

    resolved_coach_id = payload.coach_id
    resolved_athlete_id = acting_user_id

    if resolved_coach_id == resolved_athlete_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Coach and athlete must be different users",
        )

    now = _utcnow()
    await expire_stale_links(db, athlete_id=resolved_athlete_id, now=now)

    live_stmt = select(CoachAthleteLink).where(
        CoachAthleteLink.athlete_id == resolved_athlete_id,
        CoachAthleteLink.status.in_(LIVE_LINK_STATUSES),
    )
    existing_live: CoachAthleteLink | None = (await db.execute(live_stmt)).scalar_one_or_none()
    if existing_live is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Athlete already has an active or pending coaching relationship",
        )

    profile = await _fetch_coach_profile(str(resolved_coach_id))
    coaching = profile.get("coaching") or {}
    if not coaching.get("enabled"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Coach is not available for coaching",
        )

    note_value = payload.note.strip() if payload.note and payload.note.strip() else None
    expires_at = now + timedelta(days=max(1, settings.LINK_PENDING_TTL_DAYS))
    settlement_mode = (settings.DEFAULT_SETTLEMENT_MODE or "off_platform").strip() or "off_platform"

    link = CoachAthleteLink(
        coach_id=resolved_coach_id,
        athlete_id=resolved_athlete_id,
        status=CoachAthleteStatus.pending.value,
        settlement_mode=settlement_mode,
        note=note_value,
        expires_at=expires_at,
    )
    db.add(link)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Athlete already has an active or pending coaching relationship",
        ) from exc

    _log_coach_athlete_event(
        db=db,
        link_id=link.id,
        actor_id=acting_user_id,
        event_type="link_created",
        payload={
            "status": CoachAthleteStatus.pending.value,
            "initiated_by": "athlete",
            "expires_at": expires_at.isoformat(),
        },
    )

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Athlete already has an active or pending coaching relationship",
        ) from exc
    await db.refresh(link)
    logger.info(
        "crm_link_created",
        link_id=link.id,
        coach_id=link.coach_id,
        athlete_id=link.athlete_id,
        actor_id=acting_user_id,
        status=link.status,
    )
    return CoachAthleteLinkResponse.model_validate(link)


async def create_note_for_link(
    db: AsyncSession,
    link_id: int,
    acting_user_id: str,
    payload: CoachAthleteNoteCreate,
) -> CoachAthleteNoteResponse:
    link = await _get_link_or_404(db, link_id)
    if acting_user_id not in {link.coach_id, link.athlete_id}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")

    text_value = payload.text.strip()
    if not text_value:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Note text is required")

    note = CoachAthleteNote(
        link_id=link.id,
        author_id=acting_user_id,
        text=text_value,
        note_type=payload.note_type,
        pinned=payload.pinned,
    )
    db.add(note)
    await db.flush()

    event_payload = {
        "note_id": note.id,
        "note_type": note.note_type,
        "pinned": note.pinned,
    }
    _log_coach_athlete_event(
        db=db,
        link_id=link.id,
        actor_id=acting_user_id,
        event_type="note_created",
        payload=event_payload,
    )

    await db.commit()
    await db.refresh(note)
    logger.info(
        "crm_note_created",
        link_id=link.id,
        note_id=note.id,
        actor_id=acting_user_id,
        note_type=note.note_type,
        pinned=note.pinned,
    )
    return CoachAthleteNoteResponse.model_validate(note)


async def list_notes_for_link(
    db: AsyncSession,
    link_id: int,
    acting_user_id: str,
    limit: int = 100,
    offset: int = 0,
) -> list[CoachAthleteNoteResponse]:
    link = await _get_link_or_404(db, link_id)
    if acting_user_id not in {link.coach_id, link.athlete_id}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")

    stmt = (
        select(CoachAthleteNote)
        .where(CoachAthleteNote.link_id == link_id)
        .order_by(CoachAthleteNote.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    res = await db.execute(stmt)
    notes = res.scalars().all()
    return [CoachAthleteNoteResponse.model_validate(n) for n in notes]


async def update_note(
    db: AsyncSession,
    note_id: int,
    acting_user_id: str,
    payload: CoachAthleteNoteUpdate,
) -> CoachAthleteNoteResponse:
    stmt = (
        select(CoachAthleteNote, CoachAthleteLink)
        .join(CoachAthleteLink, CoachAthleteLink.id == CoachAthleteNote.link_id)
        .where(CoachAthleteNote.id == note_id)
    )
    res = await db.execute(stmt)
    row = res.one_or_none()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Note not found")

    note, link = row
    if acting_user_id not in {link.coach_id, link.athlete_id}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")
    if note.author_id != acting_user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only author can update note")

    updated = False
    if payload.text is not None:
        text_value = payload.text.strip()
        if not text_value:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Note text is required")
        note.text = text_value
        updated = True
    if payload.note_type is not None:
        note.note_type = payload.note_type
        updated = True
    if payload.pinned is not None:
        note.pinned = payload.pinned
        updated = True

    if not updated:
        return CoachAthleteNoteResponse.model_validate(note)

    event_payload = {
        "note_id": note.id,
        "note_type": note.note_type,
        "pinned": note.pinned,
    }
    _log_coach_athlete_event(
        db=db,
        link_id=link.id,
        actor_id=acting_user_id,
        event_type="note_updated",
        payload=event_payload,
    )

    await db.commit()
    await db.refresh(note)
    logger.info(
        "crm_note_updated",
        link_id=link.id,
        note_id=note.id,
        actor_id=acting_user_id,
        note_type=note.note_type,
        pinned=note.pinned,
    )
    return CoachAthleteNoteResponse.model_validate(note)


async def list_athletes_for_coach(
    db: AsyncSession,
    coach_id: str,
    status_filter: CoachAthleteStatus | None = None,
    tag_ids: list[int] | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[CoachAthleteLinkResponse]:
    await expire_stale_links(db, coach_id=coach_id)
    stmt = select(CoachAthleteLink).where(CoachAthleteLink.coach_id == coach_id)
    if status_filter is not None:
        stmt = stmt.where(CoachAthleteLink.status == status_filter.value)
    if tag_ids:
        stmt = (
            stmt.join(CoachAthleteLinkTag, CoachAthleteLinkTag.link_id == CoachAthleteLink.id)
            .where(CoachAthleteLinkTag.tag_id.in_(tag_ids))
            .distinct()
        )
    stmt = stmt.order_by(CoachAthleteLink.created_at.desc(), CoachAthleteLink.id.desc()).offset(offset).limit(limit)
    res = await db.execute(stmt)
    links = res.scalars().all()
    return [CoachAthleteLinkResponse.model_validate(link) for link in links]


async def list_coaches_for_athlete(
    db: AsyncSession,
    athlete_id: str,
    status_filter: CoachAthleteStatus | None = None,
    tag_ids: list[int] | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[CoachAthleteLinkResponse]:
    await expire_stale_links(db, athlete_id=athlete_id)
    stmt = select(CoachAthleteLink).where(CoachAthleteLink.athlete_id == athlete_id)
    if status_filter is not None:
        stmt = stmt.where(CoachAthleteLink.status == status_filter.value)
    if tag_ids:
        stmt = (
            stmt.join(CoachAthleteLinkTag, CoachAthleteLinkTag.link_id == CoachAthleteLink.id)
            .where(CoachAthleteLinkTag.tag_id.in_(tag_ids))
            .distinct()
        )
    stmt = stmt.order_by(CoachAthleteLink.created_at.desc(), CoachAthleteLink.id.desc()).offset(offset).limit(limit)
    res = await db.execute(stmt)
    links = res.scalars().all()
    return [CoachAthleteLinkResponse.model_validate(link) for link in links]


async def create_tag(
    db: AsyncSession,
    acting_user_id: str,
    payload: CoachAthleteTagCreate,
) -> CoachAthleteTagResponse:
    name_value = payload.name.strip()
    if not name_value:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Tag name is required")

    color_value = payload.color.strip() if payload.color else None
    owner_id = None if payload.is_global else acting_user_id

    tag = CoachAthleteTag(
        name=name_value,
        color=color_value,
        is_global=payload.is_global,
        owner_id=owner_id,
    )
    db.add(tag)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Tag with same name already exists")
    await db.refresh(tag)
    logger.info(
        "crm_tag_created",
        tag_id=tag.id,
        actor_id=acting_user_id,
        is_global=tag.is_global,
        is_active=tag.is_active,
    )
    return CoachAthleteTagResponse.model_validate(tag)


async def list_tags(
    db: AsyncSession,
    acting_user_id: str,
    include_inactive: bool = False,
) -> list[CoachAthleteTagResponse]:
    stmt = select(CoachAthleteTag).where(
        or_(
            CoachAthleteTag.is_global.is_(True),
            CoachAthleteTag.owner_id == acting_user_id,
        )
    )
    if not include_inactive:
        stmt = stmt.where(CoachAthleteTag.is_active.is_(True))
    stmt = stmt.order_by(CoachAthleteTag.name.asc())
    res = await db.execute(stmt)
    tags = res.scalars().all()
    return [CoachAthleteTagResponse.model_validate(t) for t in tags]


async def update_tag(
    db: AsyncSession,
    tag_id: int,
    acting_user_id: str,
    payload: CoachAthleteTagUpdate,
) -> CoachAthleteTagResponse:
    tag = await _get_tag_or_404(db, tag_id)
    if not tag.owner_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Global tags cannot be modified")
    if tag.owner_id != acting_user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")

    updated = False
    if payload.name is not None:
        name_value = payload.name.strip()
        if not name_value:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Tag name is required")
        tag.name = name_value
        updated = True
    if payload.color is not None:
        tag.color = payload.color.strip() if payload.color else None
        updated = True
    if payload.is_active is not None:
        tag.is_active = payload.is_active
        updated = True
    if payload.is_global is not None:
        tag.is_global = payload.is_global
        tag.owner_id = None if payload.is_global else acting_user_id
        updated = True

    if not updated:
        return CoachAthleteTagResponse.model_validate(tag)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Tag with same name already exists")
    await db.refresh(tag)
    return CoachAthleteTagResponse.model_validate(tag)


async def assign_tag_to_link(
    db: AsyncSession,
    link_id: int,
    acting_user_id: str,
    payload: CoachAthleteTagAssignRequest,
) -> CoachAthleteLinkResponse:
    link = await _get_link_or_404(db, link_id)
    if acting_user_id != link.coach_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only coach can manage tags")

    tag = await _get_tag_or_404(db, payload.tag_id)
    if not (tag.is_global or tag.owner_id == link.coach_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tag not accessible")
    if not tag.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Tag is inactive")

    link_tag = CoachAthleteLinkTag(link_id=link.id, tag_id=tag.id)
    db.add(link_tag)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Tag already assigned")

    event_payload = {
        "tag_id": tag.id,
        "tag_name": tag.name,
    }
    _log_coach_athlete_event(
        db=db,
        link_id=link.id,
        actor_id=acting_user_id,
        event_type="tag_added",
        payload=event_payload,
    )

    await db.commit()
    await db.refresh(link)
    logger.info(
        "crm_tag_assigned_to_link",
        link_id=link.id,
        tag_id=tag.id,
        actor_id=acting_user_id,
    )
    return CoachAthleteLinkResponse.model_validate(link)


async def remove_tag_from_link(
    db: AsyncSession,
    link_id: int,
    tag_id: int,
    acting_user_id: str,
) -> CoachAthleteLinkResponse:
    link = await _get_link_or_404(db, link_id)
    if acting_user_id != link.coach_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only coach can manage tags")

    stmt = select(CoachAthleteLinkTag).where(
        CoachAthleteLinkTag.link_id == link.id,
        CoachAthleteLinkTag.tag_id == tag_id,
    )
    res = await db.execute(stmt)
    link_tag: CoachAthleteLinkTag | None = res.scalar_one_or_none()
    if not link_tag:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tag assignment not found")

    tag = await _get_tag_or_404(db, tag_id)

    await db.delete(link_tag)

    event_payload = {
        "tag_id": tag.id,
        "tag_name": tag.name,
    }
    _log_coach_athlete_event(
        db=db,
        link_id=link.id,
        actor_id=acting_user_id,
        event_type="tag_removed",
        payload=event_payload,
    )

    await db.commit()
    await db.refresh(link)
    logger.info(
        "crm_tag_removed_from_link",
        link_id=link.id,
        tag_id=tag.id,
        actor_id=acting_user_id,
    )
    return CoachAthleteLinkResponse.model_validate(link)


async def update_link_status(
    db: AsyncSession,
    link_id: int,
    acting_user_id: str,
    payload: CoachAthleteLinkStatusUpdate,
) -> CoachAthleteLinkResponse:
    """Enforce role-based state transitions on CoachAthleteLink; manual activation is forbidden."""
    now = _utcnow()
    await expire_stale_links(db, link_id=link_id, now=now)

    res = await db.execute(select(CoachAthleteLink).where(CoachAthleteLink.id == link_id).with_for_update())
    link: CoachAthleteLink | None = res.scalar_one_or_none()
    if not link:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Link not found")

    if acting_user_id not in {link.coach_id, link.athlete_id}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not allowed")

    is_coach = acting_user_id == link.coach_id
    is_athlete = acting_user_id == link.athlete_id
    old_status = link.status
    target = payload.status

    if target == CoachAthleteStatus.expired:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Expired status is managed by the system",
        )

    just_activated = False
    if target == CoachAthleteStatus.active:
        if not is_coach:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only coach can activate a coaching relationship",
            )
        link_mode = (getattr(link, "settlement_mode", None) or "off_platform").strip()
        if link_mode != "off_platform":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Manual activation is not allowed for platform-managed links; link activates automatically after payment confirmation",
            )
        if old_status not in (CoachAthleteStatus.pending.value, CoachAthleteStatus.accepted.value):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invalid transition from '{old_status}' to '{target.value}'",
            )

        from .entitlement_service import get_settlement_ledger_hook
        from .subscription_client import get_user_entitlement_snapshot

        snapshot = await get_user_entitlement_snapshot(str(link.coach_id))

        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            await db.execute(
                text("SELECT pg_advisory_xact_lock(74101, hashtext(:coach_id))"),
                {"coach_id": str(link.coach_id)},
            )

        active_count = int(
            (
                await db.execute(
                    select(func.count(CoachAthleteLink.id)).where(
                        CoachAthleteLink.coach_id == link.coach_id,
                        CoachAthleteLink.status == CoachAthleteStatus.active.value,
                    )
                )
            ).scalar_one()
            or 0
        )
        if snapshot.max_active_athletes is not None and active_count >= snapshot.max_active_athletes:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "detail": "Coach active athlete limit reached",
                    "error_code": "COACH_ATHLETE_LIMIT_REACHED",
                    "max_active_athletes": snapshot.max_active_athletes,
                },
            )

        link.status = CoachAthleteStatus.active.value
        link.accepted_at = link.accepted_at or now
        link.activated_at = now
        link.expires_at = None

        entitlement = CoachingEntitlement(
            link_id=link.id,
            coach_id=str(link.coach_id),
            athlete_id=str(link.athlete_id),
            provider="off_platform",
            status="active",
            amount_minor=0,
            currency="USD",
            current_period_start=now,
            current_period_end=None,
            cancel_at_period_end=False,
        )
        db.add(entitlement)
        await db.flush()
        await get_settlement_ledger_hook().on_entitlement_activated(db, entitlement)
        just_activated = True
    elif old_status == CoachAthleteStatus.pending.value:
        if target == CoachAthleteStatus.accepted:
            if not is_coach:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only coach can accept a request")
            link.status = CoachAthleteStatus.accepted.value
            link.accepted_at = now
            link.expires_at = now + timedelta(hours=max(1, settings.LINK_ACCEPTED_TTL_HOURS))
        elif target == CoachAthleteStatus.declined:
            if not is_coach:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only coach can decline a request")
            link.status = CoachAthleteStatus.declined.value
            link.ended_at = now
            link.expires_at = None
            link.ended_reason = payload.ended_reason or "declined_by_coach"
        elif target == CoachAthleteStatus.cancelled:
            if not is_athlete:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only athlete can cancel a pending request",
                )
            link.status = CoachAthleteStatus.cancelled.value
            link.ended_at = now
            link.expires_at = None
            link.ended_reason = payload.ended_reason or "cancelled_by_athlete"
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invalid transition from '{old_status}' to '{target.value}'",
            )
    elif old_status == CoachAthleteStatus.accepted.value:
        if target == CoachAthleteStatus.cancelled:
            link.status = CoachAthleteStatus.cancelled.value
            link.ended_at = now
            link.expires_at = None
            link.ended_reason = payload.ended_reason or ("cancelled_by_coach" if is_coach else "cancelled_by_athlete")
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invalid transition from '{old_status}' to '{target.value}'",
            )
    elif old_status == CoachAthleteStatus.active.value:
        if target == CoachAthleteStatus.ended:
            from .billing_service import cancel_active_subscriptions_for_link

            await cancel_active_subscriptions_for_link(db, link_id=link.id, now=now)
            link.status = CoachAthleteStatus.ended.value
            link.ended_at = now
            link.expires_at = None
            link.ended_reason = payload.ended_reason or ("ended_by_coach" if is_coach else "ended_by_athlete")
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invalid transition from '{old_status}' to '{target.value}'",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot transition link from terminal status '{old_status}'",
        )

    event_payload: dict[str, object] = {
        "from_status": old_status,
        "to_status": link.status,
    }
    if link.ended_reason:
        event_payload["ended_reason"] = link.ended_reason
    if link.expires_at:
        event_payload["expires_at"] = link.expires_at.isoformat()
    _log_coach_athlete_event(
        db=db,
        link_id=link.id,
        actor_id=acting_user_id,
        event_type="status_changed",
        payload=event_payload,
    )

    await db.commit()
    await db.refresh(link)
    if just_activated and not link.channel_id:
        try:
            await ensure_messaging_channel_for_link(db, link)
        except Exception:
            logger.warning("update_link_status_channel_attach_failed", link_id=link.id, exc_info=True)
    return CoachAthleteLinkResponse.model_validate(link)


async def ensure_messaging_channel_for_link(db: AsyncSession, link: CoachAthleteLink) -> None:
    """Attach or reuse the unified direct messaging channel for an active coach-athlete link."""
    await _ensure_messaging_channel_for_link(db, link)


async def _ensure_messaging_channel_for_link(db: AsyncSession, link: CoachAthleteLink) -> None:
    if not MESSAGING_GATEWAY_URL:
        return
    if link.channel_id:
        return

    coach_id = link.coach_id
    athlete_id = link.athlete_id
    if not coach_id or not athlete_id:
        return

    url = f"{MESSAGING_GATEWAY_URL}/channels"
    headers: dict[str, str] = {"X-User-Id": str(coach_id)}
    if INTERNAL_GATEWAY_SECRET:
        headers["X-Internal-Secret"] = INTERNAL_GATEWAY_SECRET

    payload = {
        "type": "direct",
        "name": "Coach–athlete chat",
        "members": [str(coach_id), str(athlete_id)],
        "context_resource": {
            "type": "coach_athlete_link",
            "id": link.id,
            "owner_id": str(coach_id),
        },
        "metadata": {
            "link_id": link.id,
            "coach_id": str(coach_id),
            "athlete_id": str(athlete_id),
            "status": link.status,
        },
    }

    timeout = httpx.Timeout(3.0, connect=1.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            response = await client.post(url, headers=headers, json=payload)
        except Exception:
            logger.warning(
                "_ensure_messaging_channel_for_link: request failed | link_id=%s coach_id=%s athlete_id=%s",
                link.id,
                coach_id,
                athlete_id,
            )
            return

    if response.status_code not in (200, 201):
        logger.warning(
            "_ensure_messaging_channel_for_link: non-2xx response | link_id=%s status=%s body=%s",
            link.id,
            response.status_code,
            response.text[:200],
        )
        return

    try:
        data = response.json()
    except Exception:
        data = None
    channel_id = data.get("id") if isinstance(data, dict) else None
    if not channel_id:
        return

    link.channel_id = str(channel_id)
    db.add(link)
    await db.commit()
    await db.refresh(link)
