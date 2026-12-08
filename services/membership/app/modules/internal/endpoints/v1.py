"""Endpoint for other services only (the fallback when a membership Redis key is missing).

Not under /api/v1, never routed by the gateway, guarded by the X-Internal-Token header and
left out of the public OpenAPI document.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.dependencies import DbSessionDep
from app.events import plan_snapshot
from app.modules.memberships.dependencies import MembershipPublisherDep
from app.modules.memberships.service import MembershipService
from shared.auth import InternalCaller


def get_lookup_service(session: DbSessionDep) -> MembershipService:
    return MembershipService(session)


LookupServiceDep = Annotated[MembershipService, Depends(get_lookup_service)]

router = APIRouter(prefix="/internal", dependencies=[InternalCaller], include_in_schema=False)


@router.get("/members/{user_id}/membership")
async def get_member_membership(
    user_id: UUID, service: LookupServiceDep, publisher: MembershipPublisherDep
) -> Any:
    """Read the member's current membership from the database and write the Redis keys
    again, so the next read is served by Redis."""
    state = await service.member_state(user_id)
    await publisher.member_changed(state)
    return {
        "membership": state.membership,
        "plan": plan_snapshot(state.plan) if state.plan is not None else None,
    }
