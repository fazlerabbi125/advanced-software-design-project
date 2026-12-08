"""Events the booking service publishes for other services.

The database is the source of truth. Events are published only after the commit; if Redis
fails then, the failure is logged and the request still succeeds, as in the other services.
"""

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from shared.events import Event, publish, stream_name

logger = logging.getLogger(__name__)

BOOKING_STREAM = stream_name("booking")  # "events:booking"


class BookingEventPublisher:
    """Replaces NotificationPublisher: same publish_many(), but sends events to
    booking's Redis stream for the notification service to read.
    Call it only after the database commit."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def publish_many(self, events: list[tuple[str, dict[str, object]]]) -> None:
        # One failed event does not stop the others, and never fails a committed change.
        for event_type, data in events:
            try:
                await publish(self.redis, BOOKING_STREAM, Event(type=event_type, data=data))
            except RedisError:
                logger.exception("Could not publish booking event %s", event_type)
