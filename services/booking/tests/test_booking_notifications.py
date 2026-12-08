"""Booking tells other services what happened by publishing events, not by writing
notifications itself. The notification service turns these events into notifications."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from redis.exceptions import RedisError

from app.models.bookings import Booking, BookingResourceType
from app.modules.bookings.events import BOOKING_STREAM, BookingEventPublisher
from app.modules.bookings.service import BookingService
from shared.events import EventType


def pilates_booking() -> Booking:
    starts_at = datetime(2026, 11, 1, tzinfo=UTC)
    return Booking(
        user_id=uuid4(),
        timetable_session_id=7,
        resource_name="Pilates",
        resource_type=BookingResourceType.CLASS,
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=45),
    )


class BookingEventTests(unittest.IsolatedAsyncioTestCase):
    async def test_booking_event_uses_the_flushed_booking_id(self) -> None:
        booking = pilates_booking()
        session = MagicMock()

        async def flush() -> None:
            booking.id = 42

        session.flush = AsyncMock(side_effect=flush)
        pending: list = []

        await BookingService(MagicMock())._record_booking(
            session, pending, booking, EventType.BOOKING_CONFIRMED
        )

        # Collected only: nothing is published until the caller has committed.
        self.assertEqual(len(pending), 1)
        event_type, data = pending[0]
        self.assertEqual(event_type, "BookingConfirmed")
        self.assertEqual(data["booking_id"], 42)
        self.assertEqual(data["user_id"], str(booking.user_id))
        self.assertEqual(data["resource_name"], "Pilates")
        session.flush.assert_awaited_once()

    async def test_publisher_appends_each_event_to_the_booking_stream(self) -> None:
        redis = MagicMock()
        redis.xadd = AsyncMock(return_value="1-0")

        await BookingEventPublisher(redis).publish_many(
            [
                ("BookingConfirmed", {"booking_id": 1}),
                ("BookingCancelled", {"booking_id": 2}),
            ]
        )

        self.assertEqual(BOOKING_STREAM, "events:booking")
        calls = redis.xadd.await_args_list
        self.assertEqual([call.args[0] for call in calls], ["events:booking"] * 2)
        fields = [call.args[1] for call in calls]
        self.assertEqual(
            [item["type"] for item in fields], ["BookingConfirmed", "BookingCancelled"]
        )
        self.assertEqual(json.loads(fields[1]["data"]), {"booking_id": 2})
        # Every event gets its own id, so notification can ignore a duplicate delivery.
        self.assertNotEqual(fields[0]["id"], fields[1]["id"])

    async def test_redis_failure_is_logged_and_does_not_stop_later_events(self) -> None:
        redis = MagicMock()
        redis.xadd = AsyncMock(side_effect=[RedisError("down"), "2-0"])

        with self.assertLogs("app.modules.bookings.events", level="ERROR"):
            await BookingEventPublisher(redis).publish_many(
                [
                    ("BookingConfirmed", {"booking_id": 1}),
                    ("BookingCancelled", {"booking_id": 2}),
                ]
            )

        # The booking is already committed, so the caller must not see an error.
        self.assertEqual(redis.xadd.await_count, 2)


if __name__ == "__main__":
    unittest.main()
