"""What equipment tells other services, published on ``events:equipment`` after each commit.

- ``UnitRegistered``: unit_id, name, equipment_type, in_service. Booking keeps a copy of
  each unit so it can schedule and move equipment slots.
- ``FaultConfirmed``: unit_id (plus fault_id). Booking moves the unit's future slots to a
  free unit of the same type, or cancels them and tells the members.
- ``UnitRepaired``: unit_id. Sent when the last confirmed fault on a unit is resolved, so
  booking can use the unit again.

The database is the source of truth. If Redis fails after a commit, the request still
succeeds and the failure is logged.
"""

import logging
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.models.facilities import EquipmentFault, EquipmentUnit
from app.shared.constants import EQUIPMENT_EVENT_STREAM
from shared.events import Event, EventType, publish

logger = logging.getLogger(__name__)


def unit_data(unit: EquipmentUnit) -> dict[str, Any]:
    return {
        "unit_id": unit.id,
        "name": unit.name,
        "equipment_type": unit.equipment_type,
        "in_service": unit.in_service,
    }


class EquipmentPublisher:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def unit_registered(self, unit: EquipmentUnit) -> None:
        await self._publish(Event(type=EventType.UNIT_REGISTERED, data=unit_data(unit)))

    async def fault_confirmed(self, fault: EquipmentFault) -> None:
        await self._publish(
            Event(
                type=EventType.FAULT_CONFIRMED,
                data={"unit_id": fault.unit_id, "fault_id": fault.id},
            )
        )

    async def unit_repaired(self, unit: EquipmentUnit) -> None:
        await self._publish(Event(type=EventType.UNIT_REPAIRED, data={"unit_id": unit.id}))

    async def _publish(self, event: Event) -> None:
        try:
            await publish(self.redis, EQUIPMENT_EVENT_STREAM, event)
        except RedisError:
            logger.exception("Could not publish equipment event %s", event.type)
