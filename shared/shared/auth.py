"""Token checks used by every service except identity's own login endpoints.

Identity signs access tokens. Every other service verifies the signature and claims locally,
so no request has to call identity. Trade-off: a deactivated user or changed role only takes
effect when the current access token expires (15 minutes by default).
"""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import InvalidTokenError

from shared.settings import get_auth_settings


class UserRole(StrEnum):
    MEMBER = "member"
    STAFF = "staff"
    MANAGER = "manager"


@dataclass(frozen=True, slots=True)
class Caller:
    """The signed-in user as described by their access token."""

    id: UUID
    role: UserRole


bearer_scheme = HTTPBearer(auto_error=False)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_auth_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_access_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
        )
    except InvalidTokenError as error:
        raise ValueError("invalid token") from error
    if payload.get("type") != "access":
        raise ValueError("invalid token type")
    return payload


def get_current_caller(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> Caller:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    try:
        payload = decode_access_token(credentials.credentials)
        return Caller(id=UUID(payload["sub"]), role=UserRole(payload["role"]))
    except (KeyError, ValueError) as error:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(error)) from error


CurrentUser = Annotated[Caller, Depends(get_current_caller)]


def require_roles(*roles: UserRole) -> Callable[[Caller], Caller]:
    def role_guard(current_user: CurrentUser) -> Caller:
        if current_user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions"
            )
        return current_user

    return role_guard


def require_internal_token(
    x_internal_token: Annotated[str | None, Header()] = None,
) -> None:
    """Guard for /internal endpoints, which only other services may call.

    The gateway never routes /internal paths, and callers must also send the shared
    ``X-Internal-Token`` secret.
    """
    expected = get_auth_settings().internal_service_token.get_secret_value()
    if x_internal_token is None or not secrets.compare_digest(x_internal_token, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Internal only")


InternalCaller = Depends(require_internal_token)
