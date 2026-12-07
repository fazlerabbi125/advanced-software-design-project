"""The events notification listens to, and the notification each one becomes.

Notification reads membership's and booking's streams with its own consumer group. Each
handler opens its own database session, because it runs outside any HTTP request.
"""

import logging
from uuid import UUID

from app.core.database import session_factory
from app.core.redis import get_redis_client
from app.models.notifications import NotificationType
from app.modules.notifications.service import NotificationPublisher, NotificationService
from app.shared.constants import (
    BOOKING_EVENT_STREAM,
    MEMBERSHIP_EVENT_STREAM,
    NOTIFICATION_CONSUMER_GROUP,
)
from shared.events import Event, EventConsumer, EventType, StreamHandlers

logger = logging.getLogger(__name__)

MEMBERSHIP_NOTIFICATIONS = {
    EventType.MEMBERSHIP_ACTIVATED: NotificationType.MEMBERSHIP_PAYMENT_CONFIRMED,
    EventType.MEMBERSHIP_RENEWED: NotificationType.MEMBERSHIP_RENEWED,
    EventType.MEMBERSHIP_CANCELLED: NotificationType.MEMBERSHIP_CANCELLED,
}
BOOKING_NOTIFICATIONS = {
    EventType.BOOKING_CONFIRMED: NotificationType.BOOKING_CONFIRMED,
    EventType.BOOKING_CANCELLED: NotificationType.BOOKING_CANCELLED,
    EventType.WAITLIST_OFFERED: NotificationType.WAITLIST_OFFER_CREATED,
}


def notify(notification_type: NotificationType):
    async def handle(event: Event) -> None:
        payload = {key: value for key, value in event.data.items() if key != "user_id"}
        async with session_factory() as session:
            service = NotificationService(NotificationPublisher(get_redis_client()))
            stored = await service.record_event(
                session,
                source_event_id=event.id,
                user_id=UUID(str(event.data["user_id"])),
                event_type=notification_type,
                payload=payload,
            )
        if stored is None:
            logger.info("Event already turned into a notification: event_id=%s", event.id)

    return handle


def build_handlers() -> StreamHandlers:
    return {
        MEMBERSHIP_EVENT_STREAM: {
            event_type: notify(kind) for event_type, kind in MEMBERSHIP_NOTIFICATIONS.items()
        },
        BOOKING_EVENT_STREAM: {
            event_type: notify(kind) for event_type, kind in BOOKING_NOTIFICATIONS.items()
        },
    }


def build_consumer() -> EventConsumer:
    return EventConsumer(get_redis_client(), NOTIFICATION_CONSUMER_GROUP, build_handlers())
