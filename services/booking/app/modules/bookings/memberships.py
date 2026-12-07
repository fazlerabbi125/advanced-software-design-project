"""Booking's read-only view of membership data.

Replaces the monolith's MembershipService. The membership service owns memberships and
writes each member's current membership (with its plan) to a Redis snapshot. Booking reads
that snapshot through shared.snapshots.get_membership(), which only calls membership's
/internal endpoint when the key is missing (e.g. after a Redis restart). Booking never
reads membership's database.
"""

from http import HTTPStatus
from uuid import UUID

import httpx
from redis.asyncio import Redis

from app.core.config import get_settings
from app.core.exceptions import AppError
from shared.settings import get_auth_settings
from shared.snapshots import MembershipSnapshot, get_membership

# How long to wait for the membership service when the snapshot is missing.
MEMBERSHIP_TIMEOUT_SECONDS = 5.0


class MembershipReader:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def current(self, user_id: UUID) -> MembershipSnapshot | None:
        """The member's current membership, or None if they have none."""
        settings = get_settings()
        internal_token = get_auth_settings().internal_service_token.get_secret_value()
        try:
            async with httpx.AsyncClient(timeout=MEMBERSHIP_TIMEOUT_SECONDS) as http:
                snapshot = await get_membership(
                    self.redis,
                    http,
                    user_id,
                    membership_service_url=settings.membership_service_url,
                    internal_token=internal_token,
                )
        except httpx.HTTPError as error:
            # Snapshot missing and membership unreachable: refuse rather than guess.
            raise AppError(
                "membership information is unavailable, please try again shortly",
                HTTPStatus.SERVICE_UNAVAILABLE,
            ) from error
        return None if snapshot.membership_id is None else snapshot
