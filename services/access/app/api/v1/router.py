from fastapi import APIRouter

from app.modules.access.endpoints.v1 import router as access_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(access_router)
