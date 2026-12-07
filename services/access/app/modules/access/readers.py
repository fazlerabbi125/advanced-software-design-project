"""Access's read-only view of identity and membership data.

Identity owns user accounts and biometric templates; membership owns memberships. Each
writes a Redis snapshot that access reads through shared.snapshots, which only calls the
owning service's /internal endpoint when the key is missing (e.g. after a Redis restart).
Access never reads another service's database, so the doors keep working while identity
or membership is down, as long as their snapshots are in Redis.
"""

from enum import StrEnum
from http import HTTPStatus
from uuid import UUID

import httpx
from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.exceptions import AppError
from shared.settings import get_auth_settings
from shared.snapshots import get_identity_user, get_membership, get_user_id_for_template

# How long to wait for identity or membership when a snapshot is missing.
LOOKUP_TIMEOUT_SECONDS = 5.0


class MembershipEntitlement(StrEnum):
    """Entitlement names exactly as the membership service writes them in its snapshot.

    Access keeps its own copy of the two names it checks instead of importing
    membership's model, so the two services share only these string values.
    """

    GYM_FLOOR_ACCESS = "gym_floor_access"
    VIP_AREA_ACCESS = "vip_area_access"


def _internal_token() -> str:
    return get_auth_settings().internal_service_token.get_secret_value()


def _unavailable(service: str) -> AppError:
    # The snapshot is missing and the owning service cannot be reached: refuse rather than
    # guess, and point the member to staff (who can use a manual check-in).
    return AppError(
        f"{service} information is unavailable, please ask a member of staff",
        HTTPStatus.SERVICE_UNAVAILABLE,
    )


class IdentityReader:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def is_active(self, user_id: UUID) -> bool:
        """Whether the user exists and their account is active."""
        try:
            async with httpx.AsyncClient(timeout=LOOKUP_TIMEOUT_SECONDS) as http:
                user = await get_identity_user(
                    self.redis,
                    http,
                    user_id,
                    identity_service_url=get_settings().identity_service_url,
                    internal_token=_internal_token(),
                )
        except httpx.HTTPError as error:
            raise _unavailable("account") from error
        return user is not None and user.is_active

    async def user_for_template(self, template_id: UUID) -> UUID | None:
        """Which member a scanner's biometric template belongs to, or None if unknown."""
        try:
            async with httpx.AsyncClient(timeout=LOOKUP_TIMEOUT_SECONDS) as http:
                return await get_user_id_for_template(
                    self.redis,
                    http,
                    template_id,
                    identity_service_url=get_settings().identity_service_url,
                    internal_token=_internal_token(),
                )
        except httpx.HTTPError as error:
            raise _unavailable("account") from error


class MembershipReader:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def has_entitlement(self, user_id: UUID, entitlement: MembershipEntitlement) -> bool:
        """Whether the member's current membership is active today and includes it."""
        try:
            async with httpx.AsyncClient(timeout=LOOKUP_TIMEOUT_SECONDS) as http:
                membership = await get_membership(
                    self.redis,
                    http,
                    user_id,
                    membership_service_url=get_settings().membership_service_url,
                    internal_token=_internal_token(),
                )
        except httpx.HTTPError as error:
            raise _unavailable("membership") from error
        return membership.has_entitlement(entitlement.value)
