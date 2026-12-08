"""The equipment service against a real PostgreSQL database, and the events it publishes.

The slot-moving tests from the monolith's test_equipment_faults.py belong to booking now.
Database tests need a disposable database in BFS_TEST_DATABASE_URL and are skipped otherwise.
"""

import asyncio
import json
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4

from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.events import EquipmentPublisher
from app.models import Base, EquipmentFault, EquipmentUnit, FaultStatus
from app.modules.facilities.service import FacilitiesService, normalise_equipment_type
from app.shared.constants import EQUIPMENT_EVENT_STREAM
from shared.events import EventConsumer
from shared.exceptions import AppError
from shared.pagination import PageParams
from shared.testing import DatabaseTestCase, RedisTestCase


class RecordingPublisher(EquipmentPublisher):
    """Keeps (type, data) of each event instead of writing to Redis."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    async def _publish(self, event) -> None:
        self.events.append((event.type, event.data))


class EquipmentTypeTests(unittest.TestCase):
    def test_equipment_types_are_normalised(self):
        self.assertEqual(normalise_equipment_type("  Squat   Rack "), "squat_rack")


class PublisherTests(unittest.IsolatedAsyncioTestCase):
    """What booking receives: the stream, event names and data keys it expects."""

    async def test_events_on_the_equipment_stream(self):
        redis = AsyncMock()
        publisher = EquipmentPublisher(redis)
        rack = EquipmentUnit(id=2, name="Squat Rack 2", equipment_type="squat_rack")
        rack.in_service = True
        await publisher.unit_registered(rack)
        await publisher.fault_confirmed(EquipmentFault(id=7, unit_id=2))
        await publisher.unit_repaired(rack)

        sent = []
        for call in redis.xadd.await_args_list:
            stream, fields = call.args
            self.assertEqual(stream, EQUIPMENT_EVENT_STREAM)
            sent.append((fields["type"], json.loads(fields["data"])))
        self.assertEqual(
            sent,
            [
                (
                    "UnitRegistered",
                    {
                        "unit_id": 2,
                        "name": "Squat Rack 2",
                        "equipment_type": "squat_rack",
                        "in_service": True,
                    },
                ),
                ("FaultConfirmed", {"unit_id": 2, "fault_id": 7}),
                ("UnitRepaired", {"unit_id": 2}),
            ],
        )

    async def test_a_redis_failure_does_not_fail_the_request(self):
        redis = AsyncMock()
        redis.xadd.side_effect = RedisError("down")
        with self.assertLogs("app.events", level="ERROR"):
            await EquipmentPublisher(redis).unit_repaired(EquipmentUnit(id=2))


class RedisStreamTests(RedisTestCase):
    """Real Redis: equipment's events reach a consumer group the way booking reads them."""

    async def test_booking_style_consumer_receives_equipment_events(self):
        publisher = EquipmentPublisher(self.redis)
        rack = EquipmentUnit(id=2, name="Squat Rack 2", equipment_type="squat_rack")
        rack.in_service = True
        await publisher.unit_registered(rack)
        await publisher.fault_confirmed(EquipmentFault(id=7, unit_id=2))
        await publisher.unit_repaired(rack)

        received = []

        async def record(event):
            received.append((event.type, event.data))

        handlers = {
            EQUIPMENT_EVENT_STREAM: {
                name: record for name in ("UnitRegistered", "FaultConfirmed", "UnitRepaired")
            }
        }
        consumer = EventConsumer(self.redis, "booking", handlers)
        task = asyncio.create_task(consumer.run())
        try:
            for _ in range(50):
                if len(received) == 3:
                    break
                await asyncio.sleep(0.05)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        self.assertEqual(
            [kind for kind, _ in received], ["UnitRegistered", "FaultConfirmed", "UnitRepaired"]
        )
        self.assertEqual(received[1][1], {"unit_id": 2, "fault_id": 7})
        pending = await self.redis.xpending(EQUIPMENT_EVENT_STREAM, "booking")
        self.assertEqual(pending["pending"], 0)  # every event was acknowledged


class EquipmentServiceTests(DatabaseTestCase):
    metadata = Base.metadata

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.publisher = RecordingPublisher()
        # Any user id will do: users live in identity, so there is no foreign key.
        self.staff_id = uuid4()
        self.rack1 = await self.add_unit("Squat Rack 1")
        self.bike = await self.add_unit("Bike 1", "bike")
        self.publisher.events.clear()

    def facilities(self, session: AsyncSession) -> FacilitiesService:
        return FacilitiesService(session, self.publisher)

    async def add_unit(self, name, equipment_type="Squat rack"):
        async with self.sessions() as session:
            unit = await self.facilities(session).register_unit(name, equipment_type, "gym_floor")
            return unit.id

    async def report(self, unit_id, description="The safety catch is bent"):
        async with self.sessions() as session:
            fault = await self.facilities(session).report_fault(unit_id, uuid4(), description)
            return fault.id

    async def confirm(self, fault_id):
        async with self.sessions() as session:
            return await self.facilities(session).confirm_fault(fault_id, self.staff_id)

    async def resolve(self, fault_id):
        async with self.sessions() as session:
            return await self.facilities(session).resolve_fault(fault_id, self.staff_id)

    async def test_registering_a_unit_tells_booking(self):
        unit_id = await self.add_unit("Squat Rack 2")
        self.assertEqual(
            self.publisher.events,
            [
                (
                    "UnitRegistered",
                    {
                        "unit_id": unit_id,
                        "name": "Squat Rack 2",
                        "equipment_type": "squat_rack",
                        "in_service": True,
                    },
                )
            ],
        )

    async def test_confirming_takes_the_unit_out_of_service_and_tells_booking(self):
        fault_id = await self.report(self.rack1)
        self.assertEqual(self.publisher.events, [])  # a report alone changes nothing for booking
        fault, unit = await self.confirm(fault_id)
        self.assertEqual(
            (fault.status, fault.reviewed_by_id), (FaultStatus.CONFIRMED, self.staff_id)
        )
        self.assertFalse(unit.in_service)
        self.assertEqual(
            self.publisher.events,
            [("FaultConfirmed", {"unit_id": self.rack1, "fault_id": fault_id})],
        )
        async with self.sessions() as session:
            self.assertFalse((await session.get(EquipmentUnit, self.rack1)).in_service)
            self.assertTrue((await session.get(EquipmentUnit, self.bike)).in_service)

    async def test_unit_is_repaired_only_when_its_last_confirmed_fault_is_resolved(self):
        first, second = await self.report(self.rack1), await self.report(self.rack1)
        await self.confirm(first)
        await self.confirm(second)
        with self.assertRaises(AppError):
            await self.confirm(first)
        self.publisher.events.clear()

        await self.resolve(first)
        self.assertEqual(self.publisher.events, [])  # the second fault still keeps it out
        await self.resolve(second)
        self.assertEqual(self.publisher.events, [("UnitRepaired", {"unit_id": self.rack1})])
        async with self.sessions() as session:
            self.assertTrue((await self.facilities(session).get_unit(self.rack1)).in_service)

    async def test_dismissed_faults_and_listing(self):
        async with self.sessions() as session:
            dismissed = await self.facilities(session).dismiss_fault(
                await self.report(self.bike), self.staff_id
            )
        self.assertEqual(dismissed.status, FaultStatus.DISMISSED)
        with self.assertRaises(AppError):
            await self.resolve(dismissed.id)
        reported = await self.report(self.bike)
        async with self.sessions() as session:
            listed = await self.facilities(session).list_faults(
                PageParams(page=1, limit=20), FaultStatus.REPORTED
            )
        self.assertEqual([item.id for item in listed.items], [reported])
        self.assertEqual(self.publisher.events, [])

    async def test_unknown_unit_and_fault(self):
        with self.assertRaises(AppError) as raised:
            await self.report(999)
        self.assertEqual(raised.exception.status_code, 404)
        with self.assertRaises(AppError):
            await self.confirm(999)

    async def test_same_unit_name_registered_twice_at_once_is_a_clean_conflict(self):
        results = await asyncio.gather(
            self.add_unit("Bench 1", "bench"),
            self.add_unit("bench 1", "bench"),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(item, int) for item in results), 1)
        self.assertEqual(sum(isinstance(item, AppError) for item in results), 1)
        self.assertEqual(len(self.publisher.events), 1)


if __name__ == "__main__":
    unittest.main()
