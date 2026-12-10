from typing import Annotated

from fastapi import Depends, Request

from app.core.dependencies import DbSessionDep, RedisClientDep
from app.events import MembershipPublisher
from app.modules.memberships.payment_gateway import PaymentGateway
from app.modules.memberships.service import MembershipService


def get_payment_gateway(request: Request) -> PaymentGateway:
    return request.app.state.payment_gateway


PaymentGatewayDep = Annotated[PaymentGateway, Depends(get_payment_gateway)]


def get_membership_publisher(redis: RedisClientDep) -> MembershipPublisher:
    return MembershipPublisher(redis)


MembershipPublisherDep = Annotated[MembershipPublisher, Depends(get_membership_publisher)]


def get_membership_service(
    session: DbSessionDep, payment_gateway: PaymentGatewayDep, publisher: MembershipPublisherDep
) -> MembershipService:
    return MembershipService(session, payment_gateway, publisher)


MembershipServiceDep = Annotated[MembershipService, Depends(get_membership_service)]
