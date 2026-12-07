from typing import Annotated, Any

from fastapi import APIRouter, File, UploadFile, status

from app.core.dependencies import DbSessionDep
from app.modules.auth.dependencies import CurrentUser
from app.modules.members.dependencies import MemberServiceDep
from app.modules.members.schemas import BiometricImageResponse
from shared.exceptions import AppError, http_error

router = APIRouter(prefix="/members", tags=["members"])


@router.post(
    "/me/biometric-image",
    response_model=BiometricImageResponse,
    status_code=status.HTTP_201_CREATED,
    description="Upload your biometric enrolment image.",
)
async def upload_biometric_image(
    current_user: CurrentUser,
    session: DbSessionDep,
    service: MemberServiceDep,
    image: Annotated[UploadFile, File()],
) -> Any:
    try:
        return await service.upload_biometric_image(session, current_user.id, image)
    except AppError as error:
        raise http_error(error) from error
