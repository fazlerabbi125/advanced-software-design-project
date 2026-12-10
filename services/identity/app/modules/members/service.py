from http import HTTPStatus
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events import IdentityPublisher
from app.models.members import MemberProfile
from app.storage.biometric_images import BiometricImageStorage, UploadStream
from shared.base_service import BaseService
from shared.exceptions import AppError
from shared.helpers import utc_now


class MemberService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        storage: BiometricImageStorage,
        publisher: IdentityPublisher | None = None,
    ) -> None:
        super().__init__(session)
        self.storage = storage
        self.publisher = publisher

    async def upload_biometric_image(
        self, user_id: UUID, upload: UploadStream, *, commit: bool = True
    ) -> MemberProfile:
        profile = await self.session.scalar(
            select(MemberProfile).where(MemberProfile.user_id == user_id)
        )
        if profile is None:
            raise AppError("member profile does not exist", HTTPStatus.NOT_FOUND)
        try:
            stored_image = await self.storage.save(user_id, upload)
        except ValueError as error:
            raise AppError(str(error), HTTPStatus.UNPROCESSABLE_ENTITY) from error
        profile.biometric_image_key = stored_image.key
        profile.biometric_content_type = stored_image.content_type
        profile.biometric_uploaded_at = utc_now()
        await self.save(commit=commit)
        if commit and self.publisher is not None:
            await self.publisher.biometric_enrolled(profile)
        return profile
