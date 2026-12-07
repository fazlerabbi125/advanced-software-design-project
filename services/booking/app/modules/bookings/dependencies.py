from typing import Annotated

from fastapi import Depends

from app.core.dependencies import RedisClientDep
from app.modules.bookings.events import BookingEventPublisher
from app.modules.bookings.memberships import MembershipReader
from app.modules.bookings.service import BookingService


def get_booking_service(redis: RedisClientDep) -> BookingService:
    return BookingService(MembershipReader(redis))


def get_event_publisher(redis: RedisClientDep) -> BookingEventPublisher:
    return BookingEventPublisher(redis)


BookingServiceDep = Annotated[BookingService, Depends(get_booking_service)]
EventPublisherDep = Annotated[BookingEventPublisher, Depends(get_event_publisher)]
