"""What membership tells other services, written to Redis after each commit.

- ``membership:current:{user_id}``: the member's current membership (or none). Booking and
  access read it instead of calling membership.
- ``membership:plan:{plan_id}``: a plan's booking window, weekly limit and entitlements.
- Events on ``events:membership`` (read by notification): ``MembershipActivated``,
  ``MembershipRenewed``, ``MembershipCancelled``, ``PaymentFailed`` and ``PlanChanged``.

A snapshot and its event are written in one Redis transaction. The database is the source of
truth: if Redis fails after a commit, the request still succeeds, the stale key is deleted and
readers fall back to the internal endpoint, which rebuilds it.
"""

import logging
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.models.memberships import Membership, MembershipPlan
from app.shared.constants import MEMBERSHIP_EVENT_STREAM
from shared.events import Event, EventType, publish
from shared.snapshots import membership_key, plan_key, write_snapshot

logger = logging.getLogger(__name__)

NO_MEMBERSHIP = "none"


def plan_snapshot(plan: MembershipPlan) -> dict[str, Any]:
    return {
        "plan_id": plan.id,
        "name": plan.name,
        "is_active": plan.is_active,
        "booking_window_days": plan.booking_window_days,
        "weekly_booking_limit": plan.weekly_booking_limit,
        "entitlements": sorted(entry.entitlement.value for entry in plan.entitlements),
    }


def membership_snapshot(user_id: UUID, membership: Membership | None) -> dict[str, Any]:
    """The member's current membership; readers compare the dates with today in UTC."""
    if membership is None:
        return {
            "user_id": str(user_id),
            "membership_id": None,
            "plan_id": None,
            "status": NO_MEMBERSHIP,
            "starts_on": None,
            "ends_on": None,
        }
    return {
        "user_id": str(user_id),
        "membership_id": membership.id,
        "plan_id": membership.plan_id,
        "status": membership.status.value,
        "starts_on": membership.starts_on.isoformat(),
        "ends_on": membership.ends_on.isoformat(),
    }


@dataclass(frozen=True, slots=True)
class MemberState:
    """Everything needed to write a member's snapshot, captured inside the transaction."""

    user_id: UUID
    version: int
    membership: dict[str, Any]
    plan: MembershipPlan | None


class MembershipPublisher:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def member_changed(self, state: MemberState, event: Event | None = None) -> None:
        if state.plan is not None:
            await self.plan_changed(state.plan)
        await self._write(membership_key(state.user_id), state.version, state.membership, event)

    async def plan_changed(self, plan: MembershipPlan, event: Event | None = None) -> None:
        await self._write(plan_key(plan.id), plan.version, plan_snapshot(plan), event)

    async def event_only(self, event: Event) -> None:
        try:
            await publish(self.redis, MEMBERSHIP_EVENT_STREAM, event)
        except RedisError:
            logger.exception("Could not publish membership event %s", event.type)

    async def _write(
        self, key: str, version: int, data: dict[str, Any], event: Event | None
    ) -> None:
        try:
            await write_snapshot(
                self.redis, key, version, data, stream=MEMBERSHIP_EVENT_STREAM, event=event
            )
        except (RedisError, RuntimeError):
            logger.exception("Could not write membership snapshot %s; removing it", key)
            try:
                await self.redis.delete(key)
            except RedisError:
                logger.exception("Could not remove stale membership snapshot %s", key)


def membership_event(event_type: EventType, membership: Membership, **extra: Any) -> Event:
    plan = membership.plan
    return Event(
        type=event_type,
        data={
            "user_id": str(membership.user_id),
            "membership_id": membership.id,
            "plan_id": membership.plan_id,
            "plan_name": plan.name,
            "status": membership.status.value,
            "starts_on": membership.starts_on.isoformat(),
            "ends_on": membership.ends_on.isoformat(),
            **extra,
        },
    )
