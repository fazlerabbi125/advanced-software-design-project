from typing import Annotated, Any

from fastapi import APIRouter, Depends, status

from app.core.exceptions import AppError, http_error
from app.modules.timetable_sessions.dependencies import TimetableServiceDep
from app.modules.timetable_sessions.schemas import (
    CreateSessionRequest,
    GenerateEquipmentSlotsRequest,
    SessionResponse,
)
from app.shared.pagination import CursorParamsDep, CursorResponse
from shared.auth import CurrentUser, UserRole, require_roles

router = APIRouter(prefix="/sessions", tags=["sessions"])


@router.post(
    "",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    description="Create a timetable session.",
)
async def create_session(
    payload: CreateSessionRequest,
    service: TimetableServiceDep,
    _: Annotated[object, Depends(require_roles(UserRole.STAFF, UserRole.MANAGER))],
) -> Any:
    try:
        timetable_session = await service.create(payload)
        return timetable_session
    except AppError as error:
        raise http_error(error) from error


@router.post(
    "/equipment-slots",
    response_model=list[SessionResponse],
    status_code=status.HTTP_201_CREATED,
    description="Generate available equipment slots for one unit.",
)
async def generate_equipment_slots(
    payload: GenerateEquipmentSlotsRequest,
    service: TimetableServiceDep,
    _: Annotated[object, Depends(require_roles(UserRole.STAFF, UserRole.MANAGER))],
) -> Any:
    try:
        slots = await service.generate_equipment_slots(payload)
        return slots
    except AppError as error:
        raise http_error(error) from error


@router.get(
    "",
    response_model=CursorResponse[SessionResponse],
    description="List upcoming timetable sessions.",
)
async def list_upcoming_sessions(
    _: CurrentUser,
    service: TimetableServiceDep,
    params: CursorParamsDep,
) -> Any:
    result = await service.upcoming(params)
    return {"items": result.items, "meta": result.meta}
