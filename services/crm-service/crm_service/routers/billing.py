from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..dependencies import get_current_user_id, get_db
from ..services.billing_service import StripeBillingAdapter, create_checkout_session_for_link
from ..services.entitlement_service import get_subscription_status_for_link, process_billing_event

router = APIRouter(prefix="/crm/billing", tags=["crm-billing"])


@router.post("/links/{link_id}/checkout-session")
async def create_checkout_session(
    link_id: int,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    return await create_checkout_session_for_link(db=db, link_id=link_id, acting_user_id=user_id)


@router.get("/links/{link_id}/subscription")
async def get_subscription_status(
    link_id: int,
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    return await get_subscription_status_for_link(db=db, link_id=link_id, acting_user_id=user_id)


@router.post("/stripe/webhook", include_in_schema=False)
async def stripe_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
    stripe_signature: str | None = Header(default=None, alias="Stripe-Signature"),
) -> dict[str, str]:
    payload = await request.body()
    adapter = StripeBillingAdapter()
    domain_event = adapter.parse_webhook(payload=payload, signature=stripe_signature)
    if domain_event is None:
        return {"status": "ignored"}

    result = await process_billing_event(db, domain_event)
    return {"status": result.status}
