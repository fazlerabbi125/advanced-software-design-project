"""Events between services, carried by Redis Streams.

- Each producer appends to its own stream, ``events:<service>`` (e.g. ``events:membership``).
- Each consuming service reads with its own consumer group, so every service receives every
  event once (fan-out). Two instances of the same service would share the work.
- A message is acknowledged (``XACK``) only after its handler succeeds. A failed message stays
  pending and is retried after an increasing, jittered delay (about 1, 2, 4, 8 s); after
  ``EVENT_MAX_DELIVERIES`` it moves to ``events:dead``.
- Messages in one read batch are handled one after another, but a failed message does not stop
  the batch: a later message can complete before the earlier failed one succeeds on retry.
  After a failure, each stream's pending messages are retried before new ones are read from
  that stream; other streams keep reading new messages.
- Delivery is at-least-once, so handlers must be idempotent (e.g. notification stores the
  event id with a unique constraint).
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from shared.constants import (
    EVENT_CONSUMER_RESTART_SECONDS,
    EVENT_DEAD_LETTER_STREAM,
    EVENT_MAX_DELIVERIES,
    EVENT_READ_BATCH,
    EVENT_READ_BLOCK_MS,
    EVENT_RETRY_BASE_SECONDS,
    EVENT_RETRY_MAX_SECONDS,
    EVENT_STREAM_MAXLEN,
)
from shared.helpers import backoff_delay, utc_now

logger = logging.getLogger(__name__)


class EventType(StrEnum):
    """The contract between services: every event type any service publishes."""

    USER_REGISTERED = "UserRegistered"
    BIOMETRIC_ENROLLED = "BiometricEnrolled"
    MEMBERSHIP_ACTIVATED = "MembershipActivated"
    MEMBERSHIP_RENEWED = "MembershipRenewed"
    MEMBERSHIP_CANCELLED = "MembershipCancelled"
    PAYMENT_FAILED = "PaymentFailed"
    PLAN_CHANGED = "PlanChanged"
    # Published by booking.
    BOOKING_CONFIRMED = "BookingConfirmed"
    BOOKING_CANCELLED = "BookingCancelled"
    WAITLIST_OFFERED = "WaitlistOffered"
    # Published by equipment.
    UNIT_REGISTERED = "UnitRegistered"
    FAULT_CONFIRMED = "FaultConfirmed"
    UNIT_REPAIRED = "UnitRepaired"


def stream_name(service: str) -> str:
    return f"events:{service}"


@dataclass(frozen=True, slots=True)
class Event:
    type: str
    data: dict[str, Any]
    id: str = field(default_factory=lambda: str(uuid4()))
    occurred_at: datetime = field(default_factory=utc_now)


def encode_event(event: Event) -> dict[str, str]:
    return {
        "id": event.id,
        "type": event.type,
        "occurred_at": event.occurred_at.isoformat(),
        "data": json.dumps(event.data, separators=(",", ":"), default=str),
    }


def decode_event(fields: Mapping[str, str]) -> Event:
    return Event(
        id=fields["id"],
        type=fields["type"],
        occurred_at=datetime.fromisoformat(fields["occurred_at"]),
        data=json.loads(fields["data"]),
    )


async def publish(redis: Redis, stream: str, event: Event) -> str:
    """Append one event. Call it only after the database change it describes has committed."""
    return await redis.xadd(
        stream, encode_event(event), maxlen=EVENT_STREAM_MAXLEN, approximate=True
    )


Handler = Callable[[Event], Awaitable[None]]
# {stream: {event type: handler}}
StreamHandlers = Mapping[str, Mapping[str, Handler]]


async def ensure_groups(redis: Redis, group: str, streams: list[str]) -> None:
    for stream in streams:
        try:
            await redis.xgroup_create(stream, group, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise


class EventConsumer:
    """Reads this service's consumer group across several streams and runs handlers in order.

    One instance per service process. The consumer name equals the group name, so after a
    restart the same consumer picks up its own unacknowledged messages first.
    """

    def __init__(self, redis: Redis, group: str, handlers: StreamHandlers) -> None:
        self.redis = redis
        self.group = group
        self.consumer = group
        self.handlers = handlers

    async def run_forever(self, retry_seconds: float = EVENT_CONSUMER_RESTART_SECONDS) -> None:
        """Run the consumer for the life of the process. A crash is logged and the loop
        restarts, instead of dying silently inside a background task."""
        while True:
            try:
                await self.run()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Event consumer %s crashed; restarting", self.group)
                await asyncio.sleep(retry_seconds)

    async def run(self) -> None:
        streams = list(self.handlers)
        await ensure_groups(self.redis, self.group, streams)
        # "0" re-reads this consumer's pending messages; ">" reads new ones.
        positions = dict.fromkeys(streams, "0")
        while True:
            try:
                batches = await self.redis.xreadgroup(
                    self.group,
                    self.consumer,
                    positions,
                    count=EVENT_READ_BATCH,
                    block=EVENT_READ_BLOCK_MS,
                )
            except RedisTimeoutError:
                # The client's read timeout can end a blocking wait before Redis answers.
                # Nothing arrived in that time, so just wait again.
                continue
            highest_attempt, streams_with_pending = await self.handle_batches(batches, positions)
            for stream in streams:
                if positions[stream] == "0" and stream not in streams_with_pending:
                    positions[stream] = ">"  # nothing pending left: read new messages
            if highest_attempt:
                # Go back to the pending list so failed messages are retried, waiting longer
                # after each failed delivery.
                positions = dict.fromkeys(streams, "0")
                await asyncio.sleep(
                    backoff_delay(
                        highest_attempt, EVENT_RETRY_BASE_SECONDS, EVENT_RETRY_MAX_SECONDS
                    )
                )

    async def handle_batches(
        self, batches: list[Any] | None, positions: Mapping[str, str]
    ) -> tuple[int, set[str]]:
        """Handle each message read in one XREADGROUP call, one after another; a failure does
        not stop the rest.

        Returns the most deliveries of any message that failed (0 = none failed) and the
        streams whose pending list still had messages.
        """
        highest_attempt = 0
        streams_with_pending: set[str] = set()
        for stream, messages in batches or []:
            if positions[stream] == "0" and messages:
                streams_with_pending.add(stream)
            for message_id, fields in messages:
                attempts = await self.handle(stream, message_id, fields)
                highest_attempt = max(highest_attempt, attempts)
        return highest_attempt, streams_with_pending

    async def handle(self, stream: str, message_id: str, fields: Mapping[str, str]) -> int:
        """Run one message's handler.

        Returns 0 when the message is done (handled, or moved to the dead-letter stream), or
        how many times it has been delivered when it failed and should be retried later.
        """
        try:
            event = decode_event(fields)
            handler = self.handlers[stream].get(event.type)
            if handler is not None:
                await handler(event)
        except Exception:
            logger.exception("Event handler failed: stream=%s id=%s", stream, message_id)
            attempts = await self.delivery_count(stream, message_id)
            if attempts >= EVENT_MAX_DELIVERIES:
                await self.dead_letter(stream, message_id, fields)
                return 0
            # A message can be missing from the pending list (count 0); still retry it.
            return max(attempts, 1)
        await self.redis.xack(stream, self.group, message_id)
        return 0

    async def delivery_count(self, stream: str, message_id: str) -> int:
        pending = await self.redis.xpending_range(
            stream, self.group, min=message_id, max=message_id, count=1
        )
        return int(pending[0]["times_delivered"]) if pending else 0

    async def dead_letter(self, stream: str, message_id: str, fields: Mapping[str, str]) -> None:
        logger.error("Moving event to dead-letter stream: stream=%s id=%s", stream, message_id)
        await self.redis.xadd(
            EVENT_DEAD_LETTER_STREAM,
            {**fields, "source_stream": stream, "source_id": message_id, "group": self.group},
            maxlen=EVENT_STREAM_MAXLEN,
            approximate=True,
        )
        await self.redis.xack(stream, self.group, message_id)
