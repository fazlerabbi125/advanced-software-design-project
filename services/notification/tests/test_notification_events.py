"""Notification turning events into stored and live notifications (need Postgres and Redis)."""

import asyncio
import json
from uuid import uuid4

from sqlalchemy import func, select

from app import events as notification_events
from app.events import BOOKING_NOTIFICATIONS, MEMBERSHIP_NOTIFICATIONS, build_handlers
from app.models import Base, Notification, NotificationType
from app.modules.notifications.service import (
    NotificationFeed,
    NotificationPublisher,
    NotificationService,
)
from app.shared.constants import MEMBERSHIP_EVENT_STREAM
from shared.events import Event, EventConsumer, EventType, ensure_groups, publish
from shared.testing import DatabaseTestCase, RedisTestCase


class NotificationEventTests(DatabaseTestCase, RedisTestCase):
    metadata = Base.metadata

    async def asyncSetUp(self) -> None:
        await RedisTestCase.asyncSetUp(self)
        await DatabaseTestCase.asyncSetUp(self)
        self.service = NotificationService(NotificationPublisher(self.redis))

    async def asyncTearDown(self) -> None:
        await DatabaseTestCase.asyncTearDown(self)
        await RedisTestCase.asyncTearDown(self)

    async def count(self) -> int:
        async with self.sessions() as session:
            return await session.scalar(select(func.count(Notification.id)))

    async def record(self, event_id: str, user_id=None) -> Notification | None:
        async with self.sessions() as session:
            return await self.service.record_event(
                session,
                source_event_id=event_id,
                user_id=user_id or uuid4(),
                event_type=NotificationType.MEMBERSHIP_CANCELLED,
                payload={"membership_id": 1},
            )

    async def test_the_same_event_twice_creates_one_notification(self) -> None:
        first = await self.record("evt-1")
        second = await self.record("evt-1")
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(await self.count(), 1)

    async def test_recorded_notification_is_pushed_to_the_members_channel(self) -> None:
        user_id = uuid4()
        pubsub = self.redis.pubsub()
        await pubsub.subscribe(NotificationPublisher.channel(user_id))
        await pubsub.get_message(timeout=1)  # subscribe confirmation
        notification = await self.record("evt-live", user_id)
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2)
        await pubsub.aclose()
        self.assertEqual(json.loads(message["data"])["id"], notification.id)

    async def test_mark_read_saves_and_is_scoped_to_the_member(self) -> None:
        user_id = uuid4()
        notification = await self.record("evt-read", user_id)
        feed = NotificationFeed(self.redis)
        async with self.sessions() as session:
            self.assertIsNone(await feed.mark_read(session, uuid4(), notification.id))
            read = await feed.mark_read(session, user_id, notification.id)
        self.assertTrue(read.is_read)
        async with self.sessions() as session:
            stored = await session.get(Notification, notification.id)
        self.assertTrue(stored.is_read)
        self.assertEqual(stored.read_at.utcoffset().total_seconds(), 0)

    async def test_membership_event_from_the_stream_becomes_one_notification(self) -> None:
        user_id = uuid4()
        event = Event(
            type=EventType.MEMBERSHIP_ACTIVATED,
            data={"user_id": str(user_id), "membership_id": 7, "ends_on": "2027-01-05"},
        )
        await publish(self.redis, MEMBERSHIP_EVENT_STREAM, event)
        await publish(self.redis, MEMBERSHIP_EVENT_STREAM, event)  # redelivered duplicate

        # Point the consumer's handlers at this test's schema and Redis.
        original_factory = notification_events.session_factory
        original_redis = notification_events.get_redis_client
        notification_events.session_factory = self.sessions
        notification_events.get_redis_client = lambda: self.redis
        handlers = build_handlers()
        await ensure_groups(self.redis, "notification-test", list(handlers))
        consumer = EventConsumer(self.redis, "notification-test", handlers)
        task = asyncio.create_task(consumer.run())
        try:
            for _ in range(100):
                pending = await self.redis.xpending(MEMBERSHIP_EVENT_STREAM, "notification-test")
                if await self.count() and pending["pending"] == 0:
                    break
                await asyncio.sleep(0.1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            notification_events.session_factory = original_factory
            notification_events.get_redis_client = original_redis

        async with self.sessions() as session:
            rows = list((await session.scalars(select(Notification))).all())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].user_id, user_id)
        self.assertEqual(rows[0].event_type, NotificationType.MEMBERSHIP_PAYMENT_CONFIRMED)
        self.assertEqual(rows[0].payload, {"membership_id": 7, "ends_on": "2027-01-05"})
        self.assertEqual(rows[0].source_event_id, event.id)

    def test_every_user_facing_event_has_a_notification_type(self) -> None:
        self.assertEqual(
            set(MEMBERSHIP_NOTIFICATIONS) | set(BOOKING_NOTIFICATIONS),
            {
                EventType.MEMBERSHIP_ACTIVATED,
                EventType.MEMBERSHIP_RENEWED,
                EventType.MEMBERSHIP_CANCELLED,
                EventType.BOOKING_CONFIRMED,
                EventType.BOOKING_CANCELLED,
                EventType.WAITLIST_OFFERED,
            },
        )
