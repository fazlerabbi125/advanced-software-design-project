from typing import Annotated

from fastapi import Depends

from app.core.dependencies import RedisClientDep
from app.modules.bookings.events import BookingEventPublisher
from app.modules.bookings.service import BookingService
from app.modules.memberships.dependencies import MembershipServiceDep


def get_booking_service(
    memberships: MembershipServiceDep,
) -> BookingService:
    return BookingService(memberships)


def get_event_publisher(redis: RedisClientDep) -> BookingEventPublisher:
    return BookingEventPublisher(redis)


BookingServiceDep = Annotated[BookingService, Depends(get_booking_service)]
EventPublisherDep = Annotated[BookingEventPublisher, Depends(get_event_publisher)]