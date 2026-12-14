"""Device push token registration endpoints for Messaging Service."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from database import get_db
from fastapi import APIRouter, Depends, Header, HTTPException
from models import DevicePushToken
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from utils import firebase_uid_to_uuid

router = APIRouter(prefix="/messaging/push-tokens", tags=["push-tokens"])

ALLOWED_PLATFORMS = {"ios", "android", "web"}


class RegisterPushTokenRequest(BaseModel):
    """Request model for registering/upserting a device push token."""

    token: str = Field(..., min_length=1, max_length=512, description="Device push token")
    platform: str = Field(..., description="Client platform: ios, android, or web")

    @field_validator("token")
    @classmethod
    def validate_token(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("token cannot be empty")
        if len(cleaned) > 512:
            raise ValueError("token cannot exceed 512 characters")
        return cleaned

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: str) -> str:
        normalized = v.strip().lower()
        if normalized not in ALLOWED_PLATFORMS:
            raise ValueError("platform must be one of: ios, android, web")
        return normalized


class PushTokenResponse(BaseModel):
    """Response model for a registered device push token."""

    id: str
    user_id: str
    token: str
    platform: str
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PushTokenListResponse(BaseModel):
    """Response model for listing a user's device push tokens."""

    tokens: list[PushTokenResponse]


def get_user_uuid(x_user_id: str | None = Header(None)) -> UUID:
    """Extract and normalize authenticated user UUID from X-User-Id header."""
    if not x_user_id:
        raise HTTPException(status_code=401, detail="X-User-Id header is required")
    try:
        return firebase_uid_to_uuid(x_user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user ID format")


def _to_response(row: DevicePushToken) -> PushTokenResponse:
    return PushTokenResponse(
        id=str(row.id),
        user_id=str(row.user_id),
        token=row.token,
        platform=row.platform,
        updated_at=row.updated_at,
    )


@router.post("", response_model=PushTokenResponse, status_code=201)
async def register_push_token(
    request: RegisterPushTokenRequest,
    db: Session = Depends(get_db),
    user_uuid: UUID = Depends(get_user_uuid),
) -> PushTokenResponse:
    """Idempotently register or update a push token for the authenticated user."""
    now = datetime.utcnow()
    existing = (
        db.query(DevicePushToken)
        .filter(and_(DevicePushToken.user_id == user_uuid, DevicePushToken.token == request.token))
        .first()
    )
    if existing is not None:
        existing.platform = request.platform
        existing.updated_at = now
        db.commit()
        db.refresh(existing)
        return _to_response(existing)

    row = DevicePushToken(
        id=uuid4(),
        user_id=user_uuid,
        token=request.token,
        platform=request.platform,
        updated_at=now,
    )
    db.add(row)
    try:
        db.commit()
        db.refresh(row)
        return _to_response(row)
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(DevicePushToken)
            .filter(and_(DevicePushToken.user_id == user_uuid, DevicePushToken.token == request.token))
            .first()
        )
        if existing is None:
            raise HTTPException(status_code=500, detail="Failed to register push token")
        existing.platform = request.platform
        existing.updated_at = now
        db.commit()
        db.refresh(existing)
        return _to_response(existing)


@router.get("", response_model=PushTokenListResponse)
async def list_push_tokens(
    db: Session = Depends(get_db),
    user_uuid: UUID = Depends(get_user_uuid),
) -> PushTokenListResponse:
    """List device push tokens belonging to the authenticated user."""
    rows = (
        db.query(DevicePushToken)
        .filter(DevicePushToken.user_id == user_uuid)
        .order_by(DevicePushToken.updated_at.desc(), DevicePushToken.id.asc())
        .all()
    )
    return PushTokenListResponse(tokens=[_to_response(row) for row in rows])


@router.delete("/{token}", status_code=200)
async def delete_push_token(
    token: str,
    db: Session = Depends(get_db),
    user_uuid: UUID = Depends(get_user_uuid),
) -> dict[str, str]:
    """Delete a device push token owned by the authenticated user."""
    row = (
        db.query(DevicePushToken)
        .filter(and_(DevicePushToken.user_id == user_uuid, DevicePushToken.token == token))
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Push token not found")

    db.delete(row)
    db.commit()
    return {"status": "deleted", "token": token}
