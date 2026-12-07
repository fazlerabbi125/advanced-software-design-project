"""Equipment units and the fault workflow: reported, then confirmed or dismissed, then resolved.

The service never touches bookings: booking owns them. Every change ends with
``BaseService.save``. Once a change other services care about has committed, the service
publishes an event on ``events:equipment`` (see ``app.events``). Booking reacts to
``FaultConfirmed`` by moving or cancelling the unit's future slots.
"""

from datetime import datetime
from http import HTTPStatus
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.events import EquipmentPublisher
from app.models.facilities import EquipmentFault, EquipmentUnit, FaultStatus
from app.shared.helpers import utc_now
from app.shared.pagination import PageMeta, PageParams, PageResult
from shared.base_service import BaseService


def normalise_equipment_type(value: str) -> str:
    """'Squat rack' and 'squat_rack' name the same type."""
    return "_".join(value.strip().lower().split())


class FacilitiesService(BaseService):
    def __init__(self, publisher: EquipmentPublisher) -> None:
        self.publisher = publisher

    async def register_unit(
        self,
        session: AsyncSession,
        name: str,
        equipment_type: str,
        zone: str,
        *,
        commit: bool = True,
    ) -> EquipmentUnit:
        name = name.strip()
        taken = await session.scalar(
            select(EquipmentUnit.id).where(func.lower(EquipmentUnit.name) == name.lower())
        )
        if taken is not None:
            raise AppError(f"a unit called {name!r} already exists", HTTPStatus.CONFLICT)
        unit = EquipmentUnit(
            name=name, equipment_type=normalise_equipment_type(equipment_type), zone=zone
        )
        session.add(unit)
        try:
            await self.save(session, commit=commit)
        except IntegrityError as error:
            # Another request registered the same name between the check and the insert.
            raise AppError(f"a unit called {name!r} already exists", HTTPStatus.CONFLICT) from error
        if commit:
            await self.publisher.unit_registered(unit)
        return unit

    async def list_units(
        self, session: AsyncSession, params: PageParams, equipment_type: str | None = None
    ) -> PageResult[EquipmentUnit]:
        filters = []
        if equipment_type is not None:
            filters.append(EquipmentUnit.equipment_type == normalise_equipment_type(equipment_type))
        total_count = (
            await session.scalar(select(func.count(EquipmentUnit.id)).where(*filters)) or 0
        )
        statement = (
            select(EquipmentUnit)
            .where(*filters)
            .order_by(EquipmentUnit.equipment_type, EquipmentUnit.name, EquipmentUnit.id)
            .offset(params.offset)
            .limit(params.limit)
        )
        return PageResult(
            items=list((await session.scalars(statement)).all()),
            meta=PageMeta(
                page=params.page,
                limit=params.limit,
                total_pages=(total_count + params.limit - 1) // params.limit,
                total_count=total_count,
            ),
        )

    async def get_unit(self, session: AsyncSession, unit_id: int) -> EquipmentUnit:
        unit = await session.get(EquipmentUnit, unit_id)
        if unit is None:
            raise AppError("equipment unit was not found", HTTPStatus.NOT_FOUND)
        return unit

    async def report_fault(
        self,
        session: AsyncSession,
        unit_id: int,
        reporter_id: UUID,
        description: str,
        *,
        commit: bool = True,
    ) -> EquipmentFault:
        await self.get_unit(session, unit_id)
        fault = EquipmentFault(
            unit_id=unit_id,
            reported_by_id=reporter_id,
            description=description.strip(),
            status=FaultStatus.REPORTED,
        )
        session.add(fault)
        await self.save(session, commit=commit)
        return fault

    async def list_faults(
        self, session: AsyncSession, params: PageParams, status: FaultStatus | None = None
    ) -> PageResult[EquipmentFault]:
        filters = []
        if status is not None:
            filters.append(EquipmentFault.status == status)
        total_count = (
            await session.scalar(select(func.count(EquipmentFault.id)).where(*filters)) or 0
        )
        statement = (
            select(EquipmentFault)
            .where(*filters)
            .order_by(EquipmentFault.created_at.desc(), EquipmentFault.id.desc())
            .offset(params.offset)
            .limit(params.limit)
        )
        return PageResult(
            items=list((await session.scalars(statement)).all()),
            meta=PageMeta(
                page=params.page,
                limit=params.limit,
                total_pages=(total_count + params.limit - 1) // params.limit,
                total_count=total_count,
            ),
        )

    async def confirm_fault(
        self,
        session: AsyncSession,
        fault_id: int,
        staff_id: UUID,
        now: datetime | None = None,
        *,
        commit: bool = True,
    ) -> tuple[EquipmentFault, EquipmentUnit]:
        """Confirm a reported fault and take its unit out of service.

        Only this unit is locked. Moving its slots is booking's job, including locking the
        other units of the same type, so two faults confirmed at once cannot move slots onto
        the same unit.
        """
        fault = await self._locked_fault(session, fault_id, FaultStatus.REPORTED)
        unit = await session.scalar(
            select(EquipmentUnit).where(EquipmentUnit.id == fault.unit_id).with_for_update()
        )
        fault.status = FaultStatus.CONFIRMED
        fault.reviewed_by_id = staff_id
        fault.reviewed_at = now or utc_now()
        unit.in_service = False
        await self.save(session, commit=commit)
        if commit:
            await self.publisher.fault_confirmed(fault)
        return fault, unit

    async def dismiss_fault(
        self, session: AsyncSession, fault_id: int, staff_id: UUID, *, commit: bool = True
    ) -> EquipmentFault:
        fault = await self._locked_fault(session, fault_id, FaultStatus.REPORTED)
        fault.status = FaultStatus.DISMISSED
        fault.reviewed_by_id = staff_id
        fault.reviewed_at = utc_now()
        await self.save(session, commit=commit)
        return fault

    async def resolve_fault(
        self, session: AsyncSession, fault_id: int, staff_id: UUID, *, commit: bool = True
    ) -> EquipmentFault:
        """Mark a confirmed fault repaired; the unit returns once it has no other open fault."""
        fault = await self._locked_fault(session, fault_id, FaultStatus.CONFIRMED)
        fault.status = FaultStatus.RESOLVED
        fault.resolved_by_id = staff_id
        fault.resolved_at = utc_now()
        unit = await session.scalar(
            select(EquipmentUnit).where(EquipmentUnit.id == fault.unit_id).with_for_update()
        )
        still_faulty = await session.scalar(
            select(func.count(EquipmentFault.id)).where(
                EquipmentFault.unit_id == unit.id,
                EquipmentFault.status == FaultStatus.CONFIRMED,
                EquipmentFault.id != fault.id,
            )
        )
        repaired = not still_faulty and not unit.in_service
        if repaired:
            unit.in_service = True
        await self.save(session, commit=commit)
        if commit and repaired:
            await self.publisher.unit_repaired(unit)
        return fault

    async def _locked_fault(
        self, session: AsyncSession, fault_id: int, expected: FaultStatus
    ) -> EquipmentFault:
        fault = await session.scalar(
            select(EquipmentFault).where(EquipmentFault.id == fault_id).with_for_update()
        )
        if fault is None:
            raise AppError("fault was not found", HTTPStatus.NOT_FOUND)
        if fault.status != expected:
            message = f"a {fault.status.value} fault cannot be changed this way"
            raise AppError(message, HTTPStatus.CONFLICT)
        return fault
