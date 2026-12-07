from fastapi import APIRouter

from app.modules.auth.endpoints.v1 import router as auth_router
from app.modules.members.endpoints.v1 import router as members_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(auth_router)
api_router.include_router(members_router)
