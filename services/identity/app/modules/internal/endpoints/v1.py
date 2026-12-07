"""Endpoints for other services only.

They are not under /api/v1, the gateway never routes /internal, they need the shared
X-Internal-Token header, and they are left out of the public OpenAPI document (they are
infrastructure, not part of the business interface the decomposition analysed).
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.dependencies import DbSessionDep
from app.events import user_snapshot
from app.modules.auth.dependencies import IdentityPublisherDep
from app.modules.internal.service import IdentityLookupService
from shared.auth import InternalCaller


def get_lookup_service(publisher: IdentityPublisherDep) -> IdentityLookupService:
    return IdentityLookupService(publisher)


LookupServiceDep = Annotated[IdentityLookupService, Depends(get_lookup_service)]

router = APIRouter(prefix="/internal", dependencies=[InternalCaller], include_in_schema=False)


@router.get("/users/{user_id}")
async def get_user(user_id: UUID, session: DbSessionDep, service: LookupServiceDep) -> Any:
    user = await service.user(session, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user was not found")
    return user_snapshot(user)


@router.get("/templates/{template_id}")
async def get_template_owner(
    template_id: UUID, session: DbSessionDep, service: LookupServiceDep
) -> Any:
    user_id = await service.template_owner(session, template_id)
    if user_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="template is unknown")
    return {"user_id": str(user_id)}
