from fastapi import APIRouter

from app.modules.bookings.endpoints.v1 import router as bookings_router
from app.modules.timetable_sessions.endpoints.v1 import router as sessions_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(bookings_router)
api_router.include_router(sessions_router)
