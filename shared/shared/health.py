from asyncio import gather, wait_for
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, HTTPException, status

from shared.constants import HEALTH_CHECK_TIMEOUT_SECONDS

HealthCheck = Callable[[], Awaitable[bool]]


def add_health_route(application: FastAPI, *checks: HealthCheck) -> None:
    """Add ``GET /health``: 200 when every dependency answers, 503 otherwise."""

    @application.get(
        "/health",
        tags=["health"],
        description="Report whether required infrastructure is reachable.",
    )
    async def health_check() -> dict[str, str]:
        try:
            results = await wait_for(
                gather(*(check() for check in checks)), timeout=HEALTH_CHECK_TIMEOUT_SECONDS
            )
        except TimeoutError:
            results = [False]
        if not all(results):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Required dependency unavailable",
            )
        return {"status": "ok"}
