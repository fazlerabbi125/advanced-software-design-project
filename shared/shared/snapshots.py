"""Read models in Redis, owned and written by one service, read by others.

Membership writes each member's current membership and each plan's rules; identity writes
whether a user is active and which user a biometric template belongs to. Booking and access
read these keys instead of calling those services, so they never wait for an event consumer.

Writes use an optimistic Redis transaction (WATCH/MULTI/EXEC):

1. WATCH the key and read the version stored with it.
2. If our version is newer, MULTI -> HSET the snapshot (+ XADD the event) -> EXEC, so the
   snapshot and the event are written together or not at all.
3. If another client changed the key between WATCH and EXEC, EXEC fails and we retry.
4. If the stored version is already newer, only the event is published.

If a key is missing (e.g. Redis was restarted), readers call the owning service's internal
endpoint, which reads the database and writes the key again.
"""

import json
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

import httpx
from redis.asyncio import Redis
from redis.exceptions import WatchError

from shared.constants import EVENT_STREAM_MAXLEN, INTERNAL_TOKEN_HEADER, SNAPSHOT_WRITE_RETRIES
from shared.events import Event, encode_event
from shared.helpers import utc_today


def membership_key(user_id: UUID | str) -> str:
    return f"membership:current:{user_id}"


def plan_key(plan_id: int | str) -> str:
    return f"membership:plan:{plan_id}"


def identity_user_key(user_id: UUID | str) -> str:
    return f"identity:user:{user_id}"


def identity_template_key(template_id: UUID | str) -> str:
    return f"identity:template:{template_id}"


async def write_snapshot(
    redis: Redis,
    key: str,
    version: int,
    data: dict[str, Any],
    *,
    stream: str | None = None,
    event: Event | None = None,
) -> bool:
    """Store ``data`` under ``key`` unless a newer version is already there, and append
    ``event`` to ``stream`` in the same transaction. Returns True if the snapshot was stored."""
    payload = json.dumps(data, separators=(",", ":"), default=str)
    async with redis.pipeline(transaction=True) as pipe:
        for _ in range(SNAPSHOT_WRITE_RETRIES):
            try:
                await pipe.watch(key)
                stored = await pipe.hget(key, "version")
                is_newer = stored is None or int(stored) < version
                if not is_newer and event is None:
                    await pipe.reset()
                    return False
                pipe.multi()
                if is_newer:
                    pipe.hset(key, mapping={"version": str(version), "data": payload})
                if event is not None and stream is not None:
                    pipe.xadd(
                        stream,
                        encode_event(event),
                        maxlen=EVENT_STREAM_MAXLEN,
                        approximate=True,
                    )
                await pipe.execute()
                return is_newer
            except WatchError:
                continue
    raise RuntimeError(f"could not write snapshot {key}: too many concurrent changes")


async def read_snapshot(redis: Redis, key: str) -> dict[str, Any] | None:
    data = await redis.hget(key, "data")
    return None if data is None else json.loads(data)


# --- Membership read model -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlanSnapshot:
    plan_id: int
    name: str
    is_active: bool
    booking_window_days: int
    weekly_booking_limit: int
    entitlements: frozenset[str]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PlanSnapshot":
        return cls(
            plan_id=int(data["plan_id"]),
            name=str(data["name"]),
            is_active=bool(data["is_active"]),
            booking_window_days=int(data["booking_window_days"]),
            weekly_booking_limit=int(data["weekly_booking_limit"]),
            entitlements=frozenset(data["entitlements"]),
        )


@dataclass(frozen=True, slots=True)
class MembershipSnapshot:
    """A member's current membership. ``membership_id`` is None when they have none."""

    user_id: UUID
    membership_id: int | None
    plan_id: int | None
    status: str
    starts_on: date | None
    ends_on: date | None
    plan: PlanSnapshot | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any], plan: PlanSnapshot | None) -> "MembershipSnapshot":
        return cls(
            user_id=UUID(str(data["user_id"])),
            membership_id=data.get("membership_id"),
            plan_id=data.get("plan_id"),
            status=str(data["status"]),
            starts_on=date.fromisoformat(data["starts_on"]) if data.get("starts_on") else None,
            ends_on=date.fromisoformat(data["ends_on"]) if data.get("ends_on") else None,
            plan=plan,
        )

    def is_active_on(self, day: date | None = None) -> bool:
        day = day or utc_today()
        return (
            self.status == "active"
            and self.starts_on is not None
            and self.ends_on is not None
            and self.starts_on <= day <= self.ends_on
        )

    def has_entitlement(self, entitlement: str, day: date | None = None) -> bool:
        return (
            self.is_active_on(day)
            and self.plan is not None
            and entitlement in self.plan.entitlements
        )


async def get_membership(
    redis: Redis,
    http: httpx.AsyncClient,
    user_id: UUID,
    *,
    membership_service_url: str,
    internal_token: str,
) -> MembershipSnapshot:
    """Read a member's membership from Redis, falling back to membership's internal endpoint."""
    current = await read_snapshot(redis, membership_key(user_id))
    plan_data = None
    if current is not None and current.get("plan_id") is not None:
        plan_data = await read_snapshot(redis, plan_key(current["plan_id"]))
    if current is None or (current.get("plan_id") is not None and plan_data is None):
        response = await http.get(
            f"{membership_service_url.rstrip('/')}/internal/members/{user_id}/membership",
            headers={INTERNAL_TOKEN_HEADER: internal_token},
        )
        response.raise_for_status()
        body = response.json()
        current, plan_data = body["membership"], body["plan"]
    plan = PlanSnapshot.from_dict(plan_data) if plan_data else None
    return MembershipSnapshot.from_dict(current, plan)


# --- Identity read model ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IdentitySnapshot:
    user_id: UUID
    is_active: bool
    role: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "IdentitySnapshot":
        return cls(UUID(str(data["user_id"])), bool(data["is_active"]), str(data["role"]))


async def get_identity_user(
    redis: Redis,
    http: httpx.AsyncClient,
    user_id: UUID,
    *,
    identity_service_url: str,
    internal_token: str,
) -> IdentitySnapshot | None:
    data = await read_snapshot(redis, identity_user_key(user_id))
    if data is None:
        response = await http.get(
            f"{identity_service_url.rstrip('/')}/internal/users/{user_id}",
            headers={INTERNAL_TOKEN_HEADER: internal_token},
        )
        if response.status_code == httpx.codes.NOT_FOUND:
            return None
        response.raise_for_status()
        data = response.json()
    return IdentitySnapshot.from_dict(data)


async def get_user_id_for_template(
    redis: Redis,
    http: httpx.AsyncClient,
    template_id: UUID,
    *,
    identity_service_url: str,
    internal_token: str,
) -> UUID | None:
    """Which member a scanner's biometric template belongs to, or None if unknown."""
    data = await read_snapshot(redis, identity_template_key(template_id))
    if data is None:
        response = await http.get(
            f"{identity_service_url.rstrip('/')}/internal/templates/{template_id}",
            headers={INTERNAL_TOKEN_HEADER: internal_token},
        )
        if response.status_code == httpx.codes.NOT_FOUND:
            return None
        response.raise_for_status()
        data = response.json()
    return UUID(str(data["user_id"]))
