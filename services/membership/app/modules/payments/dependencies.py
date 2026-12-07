from typing import Annotated

from fastapi import Depends

from app.modules.memberships.dependencies import MembershipPublisherDep
from app.modules.payments.service import StripeWebhookService


def get_stripe_webhook_service(publisher: MembershipPublisherDep) -> StripeWebhookService:
    return StripeWebhookService(publisher)


StripeWebhookServiceDep = Annotated[StripeWebhookService, Depends(get_stripe_webhook_service)]
