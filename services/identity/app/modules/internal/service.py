from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events import IdentityPublisher
from app.models.auth import User
from app.models.members import MemberProfile
from shared.base_service import BaseService


class IdentityLookupService(BaseService):
    """Answers other services when an identity Redis key is missing, and writes the key
    again from the database so the next read is served by Redis."""

    def __init__(self, session: AsyncSession, publisher: IdentityPublisher) -> None:
        super().__init__(session)
        self.publisher = publisher

    async def user(self, user_id: UUID) -> User | None:
        user = await self.session.get(User, user_id)
        if user is not None:
            await self.publisher.user_changed(user)
        return user

    async def template_owner(self, template_id: UUID) -> UUID | None:
        profile = await self.session.scalar(
            select(MemberProfile).where(MemberProfile.biometric_template_id == template_id)
        )
        if profile is None:
            return None
        await self.publisher.template_known(profile)
        return profile.user_id
