"""What identity tells other services, written to Redis after each commit.

- ``identity:user:{id}``: whether the user is active and their role (read by access).
- ``identity:template:{template_id}``: which user a biometric template belongs to (read by
  the access scanner check-in).
- Events on ``events:identity``: ``UserRegistered`` and ``BiometricEnrolled``.

The database is the source of truth. If Redis fails after a commit, the request still
succeeds; the key is deleted so readers fall back to identity's internal endpoints.
"""

import logging
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.models.auth import User
from app.models.members import MemberProfile
from app.shared.constants import IDENTITY_EVENT_STREAM
from shared.events import Event, EventType, publish
from shared.snapshots import identity_template_key, identity_user_key, write_snapshot

logger = logging.getLogger(__name__)

# A template id never changes owner, so its snapshot never needs a newer version.
TEMPLATE_SNAPSHOT_VERSION = 1


def user_snapshot(user: User) -> dict[str, Any]:
    return {"user_id": str(user.id), "is_active": user.is_active, "role": user.role.value}


def template_snapshot(profile: MemberProfile) -> dict[str, Any]:
    return {"user_id": str(profile.user_id)}


class IdentityPublisher:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def user_registered(self, user: User, profile: MemberProfile) -> None:
        event = Event(
            type=EventType.USER_REGISTERED,
            data={"user_id": str(user.id), "email": user.email, "role": user.role.value},
        )
        await self._write(
            identity_user_key(user.id), user.version, user_snapshot(user), event=event
        )
        await self.template_known(profile)

    async def user_changed(self, user: User) -> None:
        await self._write(identity_user_key(user.id), user.version, user_snapshot(user))

    async def template_known(self, profile: MemberProfile) -> None:
        await self._write(
            identity_template_key(profile.biometric_template_id),
            TEMPLATE_SNAPSHOT_VERSION,
            template_snapshot(profile),
        )

    async def biometric_enrolled(self, profile: MemberProfile) -> None:
        event = Event(
            type=EventType.BIOMETRIC_ENROLLED,
            data={
                "user_id": str(profile.user_id),
                "template_id": str(profile.biometric_template_id),
                "uploaded_at": profile.biometric_uploaded_at,
            },
        )
        try:
            await publish(self.redis, IDENTITY_EVENT_STREAM, event)
        except RedisError:
            logger.exception("Could not publish BiometricEnrolled for user_id=%s", profile.user_id)

    async def _write(
        self, key: str, version: int, data: dict[str, Any], *, event: Event | None = None
    ) -> None:
        try:
            await write_snapshot(
                self.redis, key, version, data, stream=IDENTITY_EVENT_STREAM, event=event
            )
        except (RedisError, RuntimeError):
            logger.exception("Could not write identity snapshot %s; removing it", key)
            try:
                await self.redis.delete(key)
            except RedisError:
                logger.exception("Could not remove stale identity snapshot %s", key)
