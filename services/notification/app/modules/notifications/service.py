import asyncio
import json
import logging
from collections.abc import AsyncIterator, Iterable
from typing import Any
from uuid import UUID

from fastapi.sse import ServerSentEvent
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notifications import Notification, NotificationType
from app.modules.notifications.schemas import NotificationResponse
from app.shared.constants import NOTIFICATION_SSE_POLL_SECONDS
from shared.base_service import BaseService
from shared.helpers import utc_now

logger = logging.getLogger(__name__)


class NotificationPublisher:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    @staticmethod
    def channel(user_id: UUID) -> str:
        return f"notify:user:{user_id}"

    @staticmethod
    def payload(notification: Notification) -> str:
        data = NotificationResponse.model_validate(notification).model_dump(mode="json")
        return json.dumps(data, separators=(",", ":"))

    async def publish_many(self, notifications: Iterable[Notification]) -> None:
        messages = list(notifications)
        results = await asyncio.gather(
            *(
                self.redis.publish(self.channel(item.user_id), self.payload(item))
                for item in messages
            ),
            return_exceptions=True,
        )
        for notification, result in zip(messages, results, strict=True):
            if isinstance(result, Exception):
                logger.warning(
                    "Notification persisted but live publish failed: notification_id=%s",
                    notification.id,
                    exc_info=(type(result), result, result.__traceback__),
                )


class NotificationService(BaseService):
    """Turns events from other services into durable notifications (the Observer).

    In Part 1 the booking and membership services called an observer inside their own
    transactions. Now they publish events, and this service observes those events: it stores
    one notification per event and then pushes it to the member's live SSE stream.
    """

    def __init__(self, publisher: NotificationPublisher) -> None:
        self.publisher = publisher

    async def record_event(
        self,
        session: AsyncSession,
        *,
        source_event_id: str,
        user_id: UUID,
        event_type: NotificationType,
        payload: dict[str, Any],
        commit: bool = True,
    ) -> Notification | None:
        """Store the notification for one event. Returns None if this event was already
        stored (the stream delivers at least once)."""
        notification_id = await session.scalar(
            insert(Notification)
            .values(
                source_event_id=source_event_id,
                user_id=user_id,
                event_type=event_type,
                payload=payload,
            )
            .on_conflict_do_nothing(index_elements=[Notification.source_event_id])
            .returning(Notification.id)
        )
        if notification_id is None:
            return None
        notification = await session.get(Notification, notification_id)
        await self.save(session, commit=commit)
        if commit:
            await self.publisher.publish_many([notification])
        return notification


class NotificationFeed(BaseService):
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def unread_for_user(self, session: AsyncSession, user_id: UUID) -> list[Notification]:
        statement = (
            select(Notification)
            .where(Notification.user_id == user_id, Notification.is_read.is_(False))
            .order_by(Notification.created_at, Notification.id)
        )
        return list((await session.scalars(statement)).all())

    async def mark_read(
        self, session: AsyncSession, user_id: UUID, notification_id: int, *, commit: bool = True
    ) -> Notification | None:
        notification = await session.scalar(
            select(Notification).where(
                Notification.id == notification_id, Notification.user_id == user_id
            )
        )
        if notification is None:
            return None
        if not notification.is_read:
            notification.is_read = True
            notification.read_at = utc_now()
            await self.save(session, commit=commit)
        return notification

    async def stream(
        self, session: AsyncSession, user_id: UUID, is_disconnected: Any
    ) -> AsyncIterator[ServerSentEvent]:
        pubsub = self.redis.pubsub()
        await pubsub.subscribe(NotificationPublisher.channel(user_id))
        try:
            unread = [
                (NotificationPublisher.payload(notification), notification.id)
                for notification in await self.unread_for_user(session, user_id)
            ]
            # Release the read transaction (and its pooled connection) before the long-lived
            # live loop; this is not error handling.
            await session.rollback()
            for payload, notification_id in unread:
                yield ServerSentEvent(
                    raw_data=payload, event="notification", id=str(notification_id)
                )
            while not await is_disconnected():
                try:
                    message = await pubsub.get_message(
                        ignore_subscribe_messages=True, timeout=NOTIFICATION_SSE_POLL_SECONDS
                    )
                except RedisError:
                    logger.exception("Notification SSE subscription failed for user_id=%s", user_id)
                    return
                if message is not None and message["type"] == "message":
                    data = str(message["data"])
                    try:
                        notification_id = int(json.loads(data)["id"])
                    except (KeyError, TypeError, ValueError):
                        logger.warning(
                            "Discarded malformed notification message for user_id=%s", user_id
                        )
                        continue
                    yield ServerSentEvent(
                        raw_data=data, event="notification", id=str(notification_id)
                    )
        finally:
            cleanup_task = asyncio.create_task(
                self._close_pubsub(pubsub, NotificationPublisher.channel(user_id))
            )
            cancellation_requested = False
            while not cleanup_task.done():
                try:
                    await asyncio.shield(cleanup_task)
                except asyncio.CancelledError:
                    cancellation_requested = True
            cleanup_task.result()
            if cancellation_requested:
                raise asyncio.CancelledError

    @staticmethod
    async def _close_pubsub(pubsub: Any, channel: str) -> None:
        try:
            await pubsub.unsubscribe(channel)
        finally:
            await pubsub.aclose()
