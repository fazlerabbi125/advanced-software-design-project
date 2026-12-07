from fastapi import APIRouter

from app.modules.memberships.endpoints.v1 import router as memberships_router
from app.modules.payments.endpoints.v1 import router as payments_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(memberships_router)
api_router.include_router(payments_router)
