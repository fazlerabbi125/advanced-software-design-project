"""Events the booking service publishes for other services."""

import json
from enum import StrEnum

from redis.asyncio import Redis

STREAM = "bfs:events"  # one shared Redis stream, as in the MSA proposal


class BookingEvent(StrEnum):
    CONFIRMED = "BookingConfirmed"
    CANCELLED = "BookingCancelled"
    WAITLIST_OFFERED = "WaitlistOffered"


class BookingEventPublisher:
    """Replaces NotificationPublisher: same publish_many(), but sends events
    to the Redis stream for the notification service instead of writing
    notifications itself. Call it only after the database commit."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def publish_many(self, events: list[tuple[str, dict[str, object]]]) -> None:
        for name, data in events:
            await self.redis.xadd(STREAM, {"type": name, "data": json.dumps(data, default=str)})