"""Equipment events booking listens to, to keep its copy of units up to date.

Equipment publishes on its own stream (events:equipment). Booking reads it with its own
consumer group, so it receives every equipment event once. Delivery is at-least-once, so
each handler is safe to run twice for the same event.

The event names and data keys below were agreed with the equipment service. If equipment
changes them, change them here too.
"""

import logging

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.database import session_factory
from app.core.redis import get_redis_client
from app.models.bookings import Booking
from app.models.equipment_units import EquipmentUnit
from app.modules.bookings.events import BookingEventPublisher
from app.modules.bookings.outages import UnitOutageHandler
from app.shared.helpers import utc_now
from shared.events import Event, EventConsumer, EventType, StreamHandlers, stream_name

logger = logging.getLogger(__name__)

BOOKING_CONSUMER_GROUP = "booking"
EQUIPMENT_STREAM = stream_name("equipment")  # "events:equipment"

# Equipment event types booking reacts to. Data always carries "unit_id".
UNIT_REGISTERED = "UnitRegistered"  # data: unit_id, name, equipment_type, in_service
UNIT_UPDATED = "UnitUpdated"  # data: unit_id, name, equipment_type, in_service
FAULT_CONFIRMED = "FaultConfirmed"  # data: unit_id
UNIT_REPAIRED = "UnitRepaired"  # data: unit_id


async def save_unit(event: Event) -> None:
    """Insert the unit, or update booking's copy if it is already there."""
    data = event.data
    values = {
        "id": int(data["unit_id"]),
        "name": str(data["name"]),
        "equipment_type": str(data["equipment_type"]),
        "in_service": bool(data.get("in_service", True)),
    }
    statement = insert(EquipmentUnit).values(**values)
    statement = statement.on_conflict_do_update(
        index_elements=[EquipmentUnit.id],
        set_={key: value for key, value in values.items() if key != "id"},
    )
    async with session_factory() as db:
        await db.execute(statement)
        await db.commit()


async def take_unit_out_of_service(event: Event) -> None:
    """Mark the unit out of service, then move or cancel its future slots.

    Both are committed together. Members whose bookings were cancelled get a
    BookingCancelled event, published only after the commit.
    """
    unit_id = int(event.data["unit_id"])
    async with session_factory() as db:
        unit = await db.scalar(
            select(EquipmentUnit).where(EquipmentUnit.id == unit_id).with_for_update()
        )
        if unit is None:
            logger.warning("FaultConfirmed for unit %s, which booking has not seen", unit_id)
            return
        if not unit.in_service:
            return  # Already handled: the same event can arrive twice.
        unit.in_service = False
        outcome = await UnitOutageHandler().handle(db, unit, utc_now())  # commits
        cancelled_ids = [item.booking_id for item in outcome.cancelled]
        cancelled = (
            (await db.scalars(select(Booking).where(Booking.id.in_(cancelled_ids)))).all()
            if cancelled_ids
            else []
        )
        events = [
            (
                EventType.BOOKING_CANCELLED.value,
                {
                    "user_id": str(booking.user_id),
                    "booking_id": booking.id,
                    "timetable_session_id": booking.timetable_session_id,
                    "resource_name": booking.resource_name,
                    "resource_type": booking.resource_type.value,
                    "starts_at": booking.starts_at.isoformat(),
                    "reason": "equipment_out_of_service",
                },
            )
            for booking in cancelled
        ]
    await BookingEventPublisher(get_redis_client()).publish_many(events)


async def return_unit_to_service(event: Event) -> None:
    async with session_factory() as db:
        await db.execute(
            update(EquipmentUnit)
            .where(EquipmentUnit.id == int(event.data["unit_id"]))
            .values(in_service=True)
        )
        await db.commit()


def build_handlers() -> StreamHandlers:
    return {
        EQUIPMENT_STREAM: {
            UNIT_REGISTERED: save_unit,
            UNIT_UPDATED: save_unit,
            FAULT_CONFIRMED: take_unit_out_of_service,
            UNIT_REPAIRED: return_unit_to_service,
        }
    }


def build_consumer() -> EventConsumer:
    return EventConsumer(get_redis_client(), BOOKING_CONSUMER_GROUP, build_handlers())
