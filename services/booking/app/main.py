import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import close_db_engine, is_db_available
from app.core.redis import close_redis_client, is_cache_redis_available
from app.core.scheduler import create_scheduler
from app.events import build_consumer
from shared.exceptions import install_exception_handlers
from shared.health import add_health_route

settings = get_settings()


@asynccontextmanager
async def lifespan(application: FastAPI):
    # The System Clock actor: waitlist-offer expiry and no-show detection every minute.
    # Only one booking process should run them (ENABLE_BOOKING_JOBS=false on the others).
    scheduler = create_scheduler() if settings.enable_booking_jobs else None
    if scheduler is not None:
        scheduler.start()
    # Listen for equipment events to keep booking's copy of units up to date.
    consumer = asyncio.create_task(build_consumer().run_forever(), name="booking-events")
    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)
        consumer.cancel()
        with suppress(asyncio.CancelledError):
            await consumer
        await close_redis_client()
        await close_db_engine()


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    # Served under the service's own prefix so the gateway can route the docs too.
    docs_url="/api/v1/bookings/docs",
    openapi_url="/api/v1/bookings/openapi.json",
    redoc_url=None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if settings.enable_debug else settings.cors_allow_origins,
    allow_credentials=not settings.enable_debug,
    allow_methods=["*"],
    allow_headers=["*"],
)
install_exception_handlers(app)
app.include_router(api_router)
add_health_route(app, is_db_available, is_cache_redis_available)
