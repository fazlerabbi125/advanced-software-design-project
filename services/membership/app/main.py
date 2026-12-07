from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import close_db_engine, is_db_available
from app.core.redis import close_redis_client, is_cache_redis_available
from app.modules.internal.endpoints.v1 import router as internal_router
from app.modules.memberships.payment_gateway import PaymentGatewayFactory
from shared.exceptions import install_exception_handlers
from shared.health import add_health_route

settings = get_settings()


@asynccontextmanager
async def lifespan(application: FastAPI):
    payment_gateway = PaymentGatewayFactory.create(settings)
    application.state.payment_gateway = payment_gateway
    try:
        yield
    finally:
        await payment_gateway.aclose()
        await close_redis_client()
        await close_db_engine()


app = FastAPI(
    title=settings.app_name,
    lifespan=lifespan,
    # Served under the service's own prefix so the gateway can route the docs too.
    docs_url="/api/v1/memberships/docs",
    openapi_url="/api/v1/memberships/openapi.json",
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
app.include_router(internal_router)
add_health_route(app, is_db_available, is_cache_redis_available)
