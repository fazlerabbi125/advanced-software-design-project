import asyncio
import unittest
from unittest.mock import patch

from shared.constants import EVENT_DEAD_LETTER_STREAM
from shared.events import Event, EventConsumer, decode_event, encode_event, publish
from shared.testing import RedisTestCase

STREAM = "events:test-producer"


class EventEncodingTests(unittest.TestCase):
    def test_event_round_trips_with_utc_timestamp(self) -> None:
        event = Event(type="MembershipActivated", data={"user_id": "u-1", "ends_on": "2026-12-31"})
        decoded = decode_event(encode_event(event))
        self.assertEqual(decoded, event)
        self.assertEqual(decoded.occurred_at.utcoffset().total_seconds(), 0)


class EventConsumerTests(RedisTestCase):
    async def run_consumer_until(self, consumer: EventConsumer, done: asyncio.Event) -> None:
        task = asyncio.create_task(consumer.run())
        try:
            await asyncio.wait_for(done.wait(), timeout=10)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_each_group_receives_every_event_and_acknowledges_it(self) -> None:
        received: dict[str, list[str]] = {"notification": [], "booking": []}
        done = asyncio.Event()

        def handler(group: str):
            async def handle(event: Event) -> None:
                received[group].append(event.id)
                if all(len(ids) == 2 for ids in received.values()):
                    done.set()

            return handle

        first = await publish(self.redis, STREAM, Event(type="A", data={}))
        second = await publish(self.redis, STREAM, Event(type="A", data={}))
        consumers = [
            EventConsumer(self.redis, group, {STREAM: {"A": handler(group)}}) for group in received
        ]
        tasks = [asyncio.create_task(consumer.run()) for consumer in consumers]
        try:
            await asyncio.wait_for(done.wait(), timeout=10)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        self.assertEqual(len(received["notification"]), 2)
        self.assertEqual(len(received["booking"]), 2)
        for group in received:
            pending = await self.redis.xpending(STREAM, group)
            self.assertEqual(pending["pending"], 0, f"{group} left messages unacknowledged")
        self.assertNotEqual(first, second)

    async def test_failed_handler_is_retried_then_succeeds(self) -> None:
        attempts = 0
        done = asyncio.Event()

        async def flaky(event: Event) -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary failure")
            done.set()

        await publish(self.redis, STREAM, Event(type="A", data={}))
        consumer = EventConsumer(self.redis, "retry-group", {STREAM: {"A": flaky}})
        await self.run_consumer_until(consumer, done)
        self.assertEqual(attempts, 2)
        self.assertEqual((await self.redis.xpending(STREAM, "retry-group"))["pending"], 0)

    async def test_message_that_keeps_failing_goes_to_dead_letter_stream(self) -> None:
        async def always_fails(event: Event) -> None:
            raise RuntimeError("bad event")

        await publish(self.redis, STREAM, Event(type="A", data={"x": 1}))
        consumer = EventConsumer(self.redis, "dlq-group", {STREAM: {"A": always_fails}})
        task = asyncio.create_task(consumer.run())
        try:
            with patch("shared.events.EVENT_MAX_DELIVERIES", 2):
                for _ in range(100):
                    if await self.redis.xlen(EVENT_DEAD_LETTER_STREAM):
                        break
                    await asyncio.sleep(0.1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        dead = await self.redis.xrange(EVENT_DEAD_LETTER_STREAM)
        self.assertEqual(len(dead), 1)
        self.assertEqual(dead[0][1]["source_stream"], STREAM)
        self.assertEqual((await self.redis.xpending(STREAM, "dlq-group"))["pending"], 0)

    async def test_consumer_started_first_survives_idle_waits_then_delivers(self) -> None:
        """The real-stack order: the consumer waits on an empty stream for several read cycles
        (each can end in a client read timeout) before the first event arrives."""
        done = asyncio.Event()

        async def handle(event: Event) -> None:
            done.set()

        consumer = EventConsumer(self.redis, "idle-group", {STREAM: {"A": handle}})
        task = asyncio.create_task(consumer.run_forever())
        try:
            await asyncio.sleep(5)  # longer than two blocking reads
            self.assertFalse(task.done(), "consumer stopped while idle")
            await publish(self.redis, STREAM, Event(type="A", data={}))
            await asyncio.wait_for(done.wait(), timeout=10)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_run_forever_restarts_after_a_crash(self) -> None:
        consumer = EventConsumer(self.redis, "crash-group", {STREAM: {}})
        calls = 0
        restarted = asyncio.Event()

        async def flaky_run() -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("connection dropped")
            restarted.set()
            await asyncio.Event().wait()

        consumer.run = flaky_run
        task = asyncio.create_task(consumer.run_forever(retry_seconds=0.01))
        try:
            await asyncio.wait_for(restarted.wait(), timeout=5)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(calls, 2)

    async def test_unknown_event_types_are_acknowledged_and_skipped(self) -> None:
        done = asyncio.Event()

        async def handle_b(event: Event) -> None:
            done.set()

        await publish(self.redis, STREAM, Event(type="Unknown", data={}))
        await publish(self.redis, STREAM, Event(type="B", data={}))
        consumer = EventConsumer(self.redis, "skip-group", {STREAM: {"B": handle_b}})
        await self.run_consumer_until(consumer, done)
        self.assertEqual((await self.redis.xpending(STREAM, "skip-group"))["pending"], 0)


if __name__ == "__main__":
    unittest.main()
