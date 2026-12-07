"""Member and staff access-operation orchestration."""

import logging
from asyncio import gather
from collections.abc import Mapping
from dataclasses import dataclass
from http import HTTPStatus
from uuid import UUID

from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.models.access import AccessEvent, AccessLog, AccessZone
from app.modules.access.occupancy import ZoneOccupancy
from app.modules.access.policies import AccessPolicy
from app.modules.access.readers import IdentityReader
from app.shared.helpers import utc_now
from shared.base_service import BaseService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CheckInResult:
    access_log: AccessLog
    took_new_place: bool


class AccessService(BaseService):
    def __init__(
        self,
        occupancy: ZoneOccupancy,
        policies: Mapping[AccessZone, AccessPolicy],
        identity: IdentityReader,
    ):
        self.occupancy = occupancy
        self.policies = policies
        self.identity = identity

    async def check_in(
        self,
        session: AsyncSession,
        member_id: UUID,
        zone: AccessZone,
        source: str = "biometric",
        event: AccessEvent = AccessEvent.CHECK_IN,
        staff_id: UUID | None = None,
        reason: str | None = None,
        *,
        commit: bool = True,
    ) -> CheckInResult:
        if event == AccessEvent.MANUAL_CHECK_IN and (staff_id is None or not reason):
            raise AppError(
                "a manual check-in must record the staff member and a reason",
                HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        # Scanner and staff check-ins name the member directly, so the account itself must be
        # checked here; a disabled account is refused even if its membership is still active.
        # Identity owns accounts: access reads its snapshot, not a users table.
        if not await self.identity.is_active(member_id):
            raise AppError("this member account is not active", HTTPStatus.FORBIDDEN)
        policy = self.policies.get(zone)
        if policy is None:
            raise AppError("no access rule is set up for this zone", HTTPStatus.FORBIDDEN)
        # On success the policy has already counted the member in the zone.
        took_new_place = await policy.check(session, member_id, zone)

        access_log = AccessLog(
            member_id=member_id,
            event=event,
            zone=zone.value,
            source=source,
            occurred_at=utc_now(),
            performed_by_staff_id=staff_id,
            staff_reason=reason,
        )
        session.add(access_log)
        try:
            await self.save(session, commit=commit)
        except Exception:
            # The policy already counted the member in Redis; give the place back so a failed
            # save does not leave a phantom visitor taking a VIP place.
            if took_new_place:
                await self.release_place(member_id, zone)
            raise
        return CheckInResult(access_log=access_log, took_new_place=took_new_place)

    async def check_out(
        self, session: AsyncSession, member_id: UUID, zone: AccessZone, *, commit: bool = True
    ) -> AccessLog:
        if not await self.occupancy.is_inside(zone.value, member_id):
            raise AppError("this member is not checked in to this zone", HTTPStatus.CONFLICT)
        access_log = AccessLog(
            member_id=member_id,
            event=AccessEvent.CHECK_OUT,
            zone=zone.value,
            occurred_at=utc_now(),
        )
        session.add(access_log)
        await self.save(session, commit=commit)
        # Only free the place once the check-out is stored.
        await self.release_place(member_id, zone)
        return access_log

    async def release_place(self, member_id: UUID, zone: AccessZone) -> None:
        try:
            await self.occupancy.leave(zone.value, member_id)
        except RedisError:
            logger.exception("Unable to update occupancy for zone %s", zone.value)

    async def waitlist_position(self, member_id: UUID, zone: AccessZone) -> int | None:
        return await self.occupancy.waitlist_position(zone.value, member_id)

    async def leave_waitlist(self, member_id: UUID, zone: AccessZone) -> None:
        await self.occupancy.leave_waitlist(zone.value, member_id)

    async def current_occupancy(self) -> dict[str, int]:
        zones = tuple(AccessZone)
        counts = await gather(*(self.occupancy.count(zone.value) for zone in zones))
        return dict(zip((zone.value for zone in zones), counts, strict=True))

    async def list_member_access(self, session: AsyncSession, member_id: UUID) -> list[AccessLog]:
        result = await session.scalars(
            select(AccessLog)
            .where(AccessLog.member_id == member_id)
            .order_by(AccessLog.occurred_at.desc())
        )
        return list(result)
