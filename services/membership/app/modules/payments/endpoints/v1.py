"""Stripe webhook endpoint."""

from __future__ import annotations

import logging
from typing import Annotated, Any

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.config import Settings, get_settings
from app.core.dependencies import DbSessionDep
from app.modules.payments.dependencies import StripeWebhookServiceDep

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/payments", tags=["payments"])


def _field(stripe_object: Any, name: str) -> Any:
    try:
        return stripe_object[name]
    except KeyError:
        return None


@router.post(
    "/stripe/webhook",
    status_code=status.HTTP_200_OK,
    description="Process verified Stripe Checkout events.",
)
async def stripe_webhook(
    request: Request,
    session: DbSessionDep,
    service: StripeWebhookServiceDep,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    # Stripe signs these exact bytes; verification must happen before parsing.
    payload = await request.body()
    signature = request.headers.get("Stripe-Signature", "")
    try:
        event: Any = stripe.Webhook.construct_event(
            payload,
            signature,
            settings.stripe_webhook_secret.get_secret_value(),
        )
    except (ValueError, stripe.SignatureVerificationError) as error:
        logger.warning("Rejected Stripe webhook: invalid payload or signature")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="invalid Stripe webhook",
        ) from error

    event_type = event["type"]
    if event_type == "checkout.session.completed":
        checkout = event["data"]["object"]
        # Item access, not .get(): Stripe SDK 16.1+ objects no longer behave like dicts.
        if _field(checkout, "payment_status") != "paid":
            logger.info("Ignored unpaid Stripe Checkout event: event_id=%s", event["id"])
            return {"status": "ignored"}
        payment_succeeded = True
    elif event_type == "checkout.session.async_payment_succeeded":
        checkout = event["data"]["object"]
        payment_succeeded = True
    elif event_type in {"checkout.session.async_payment_failed", "checkout.session.expired"}:
        checkout = event["data"]["object"]
        payment_succeeded = False
    else:
        logger.info(
            "Ignored verified Stripe event: event_id=%s event_type=%s",
            event["id"],
            event_type,
        )
        return {"status": "ignored"}

    # The service commits the whole outcome and then publishes the event; the request's
    # session dependency rolls back if anything fails.
    outcome = await service.process_checkout(
        session,
        stripe_event_id=str(event["id"]),
        stripe_session_id=str(checkout["id"]),
        payment_succeeded=payment_succeeded,
    )
    logger.info(
        "Processed verified Stripe Checkout event: event_id=%s outcome=%s",
        event["id"],
        outcome,
    )
    return {"status": outcome}
