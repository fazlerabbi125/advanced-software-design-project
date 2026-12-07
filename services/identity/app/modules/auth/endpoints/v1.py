from typing import Any

from fastapi import APIRouter, status

from app.core.dependencies import DbSessionDep
from app.modules.auth.dependencies import AuthServiceDep
from app.modules.auth.schemas import (
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from shared.exceptions import AppError, http_error

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    description="Register a member account.",
)
async def register(payload: RegisterRequest, session: DbSessionDep, service: AuthServiceDep) -> Any:
    try:
        return await service.register(
            session, payload.email, payload.password, payload.name, payload.phone
        )
    except AppError as error:
        raise http_error(error) from error


@router.post("/login", response_model=TokenResponse, description="Sign in and issue JWT tokens.")
async def login(payload: LoginRequest, session: DbSessionDep, service: AuthServiceDep) -> Any:
    try:
        return await service.login(session, payload.email, payload.password)
    except AppError as error:
        raise http_error(error) from error


@router.post("/refresh", response_model=TokenResponse, description="Rotate a refresh token.")
async def refresh(payload: RefreshRequest, session: DbSessionDep, service: AuthServiceDep) -> Any:
    try:
        return await service.rotate_refresh_token(session, payload.refresh_token)
    except AppError as error:
        raise http_error(error) from error
