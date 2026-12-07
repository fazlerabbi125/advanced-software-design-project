from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events import IdentityPublisher
from app.models.auth import User
from app.models.members import MemberProfile


class IdentityLookupService:
    """Answers other services when an identity Redis key is missing, and writes the key
    again from the database so the next read is served by Redis."""

    def __init__(self, publisher: IdentityPublisher) -> None:
        self.publisher = publisher

    async def user(self, session: AsyncSession, user_id: UUID) -> User | None:
        user = await session.get(User, user_id)
        if user is not None:
            await self.publisher.user_changed(user)
        return user

    async def template_owner(self, session: AsyncSession, template_id: UUID) -> UUID | None:
        profile = await session.scalar(
            select(MemberProfile).where(MemberProfile.biometric_template_id == template_id)
        )
        if profile is None:
            return None
        await self.publisher.template_known(profile)
        return profile.user_id
