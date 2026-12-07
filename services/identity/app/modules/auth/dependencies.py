from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.dependencies import DbSessionDep, RedisClientDep
from app.core.security import decode_token
from app.events import IdentityPublisher
from app.models.auth import User, UserRole
from app.modules.auth.service import AuthService

bearer_scheme = HTTPBearer(auto_error=False)


def get_identity_publisher(redis: RedisClientDep) -> IdentityPublisher:
    return IdentityPublisher(redis)


IdentityPublisherDep = Annotated[IdentityPublisher, Depends(get_identity_publisher)]


def get_auth_service(publisher: IdentityPublisherDep) -> AuthService:
    return AuthService(publisher)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]


async def get_current_user(  # identity owns users, so it checks the database on every request
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: DbSessionDep,
    service: AuthServiceDep,
) -> User:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    try:
        payload = decode_token(credentials.credentials, expected_type="access")
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(error)) from error
    user = await service.get_user_by_id(session, payload["sub"])
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: UserRole) -> Callable[[User], User]:
    def role_guard(current_user: CurrentUser) -> User:
        if current_user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions"
            )
        return current_user

    return role_guard
