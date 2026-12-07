"""Events the booking service publishes for other services."""

from redis.asyncio import Redis

from shared.events import Event, publish, stream_name

BOOKING_STREAM = stream_name("booking")  # "events:booking"


class BookingEventPublisher:
    """Replaces NotificationPublisher: same publish_many(), but sends events to
    booking's Redis stream for the notification service to read.
    Call it only after the database commit."""

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def publish_many(self, events: list[tuple[str, dict[str, object]]]) -> None:
        for event_type, data in events:
            await publish(self.redis, BOOKING_STREAM, Event(type=event_type, data=data))
