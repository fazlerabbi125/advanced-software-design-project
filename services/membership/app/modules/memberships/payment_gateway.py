"""Payment gateway contract and provider selection."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.config import Settings


class PaymentStatus(StrEnum):
    PENDING = "pending"  # Stripe Checkout session created, awaiting webhook
    APPROVED = "approved"  # Payment confirmed by webhook
    DECLINED = "declined"


@dataclass(frozen=True, slots=True)
class PaymentResult:
    reference: str  # Stripe Checkout Session ID (cs_test_...)
    status: PaymentStatus
    amount_minor: int
    currency: str
    checkout_url: str | None = None  # Redirect the member here to complete payment


class PaymentGateway(ABC):
    """Interface every payment provider must satisfy.

    ``create_checkout`` creates a payment session and returns a ``PaymentResult``.
    The result status will be ``PENDING`` for redirect-based flows (Stripe
    Checkout). The membership is only activated after a verified webhook
    event — never based on the browser return URL.
    """

    @abstractmethod
    async def create_checkout(
        self, amount_minor: int, currency: str, *, plan_name: str
    ) -> PaymentResult:
        """Create a provider-hosted Checkout session."""

    @abstractmethod
    async def aclose(self) -> None:
        """Release resources held by this gateway."""


class StripeCheckoutGateway(PaymentGateway):
    """Create Stripe Checkout sessions; verified webhooks determine payment outcomes."""

    def __init__(self, secret_key: str, success_url: str, cancel_url: str | None = None) -> None:
        import stripe

        self._http_client = stripe.HTTPXClient()
        self._client = stripe.StripeClient(secret_key, http_client=self._http_client)
        self._success_url = success_url
        self._cancel_url = cancel_url

    async def create_checkout(
        self, amount_minor: int, currency: str, *, plan_name: str
    ) -> PaymentResult:
        params: dict[str, object] = {
            "line_items": [
                {
                    "price_data": {
                        "currency": currency.lower(),
                        "product_data": {"name": plan_name},
                        "unit_amount": amount_minor,
                    },
                    "quantity": 1,
                }
            ],
            "mode": "payment",
            "success_url": self._success_url,
        }
        if self._cancel_url is not None:
            params["cancel_url"] = self._cancel_url
        session = await self._client.v1.checkout.sessions.create_async(params=params)
        return PaymentResult(
            reference=session.id,
            status=PaymentStatus.PENDING,
            amount_minor=amount_minor,
            currency=currency.upper(),
            checkout_url=session.url,
        )

    async def aclose(self) -> None:
        await self._http_client.close_async()


class PaymentGatewayFactory:
    """Create the configured payment gateway."""

    @staticmethod
    def create(settings: Settings) -> PaymentGateway:
        if settings.payment_provider != "stripe":
            raise ValueError(f"unsupported payment provider: {settings.payment_provider}")
        return StripeCheckoutGateway(
            secret_key=settings.stripe_secret_key.get_secret_value(),
            success_url=str(settings.stripe_success_url),
            cancel_url=(
                str(settings.stripe_cancel_url) if settings.stripe_cancel_url is not None else None
            ),
        )
