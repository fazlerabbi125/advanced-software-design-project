from fastapi import APIRouter

from app.modules.facilities.endpoints.v1 import router as equipment_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(equipment_router)
