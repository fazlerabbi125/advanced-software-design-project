from typing import Annotated

from fastapi import Depends

from app.core.dependencies import DbSessionDep
from app.modules.memberships.dependencies import MembershipPublisherDep
from app.modules.payments.service import StripeWebhookService


def get_stripe_webhook_service(
    session: DbSessionDep, publisher: MembershipPublisherDep
) -> StripeWebhookService:
    return StripeWebhookService(session, publisher)


StripeWebhookServiceDep = Annotated[StripeWebhookService, Depends(get_stripe_webhook_service)]
