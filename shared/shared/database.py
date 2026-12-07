from collections.abc import AsyncIterator, Callable

from sqlalchemy import URL, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)


def create_engine(url: URL, *, echo: bool = False) -> AsyncEngine:
    """Create a service's engine. Every connection uses the UTC time zone, so SQL ``now()``
    and ``CURRENT_DATE`` agree with ``shared.helpers.utc_now()``."""
    return create_async_engine(
        url,
        pool_pre_ping=True,
        echo=echo,
        connect_args={"server_settings": {"timezone": "UTC"}},
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


def session_dependency(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[[], AsyncIterator[AsyncSession]]:
    """Build the per-request session dependency.

    If anything fails after a flush but before a service commits (for example an
    ``AppError`` raised after a row lock), the open transaction is rolled back here, so
    endpoints never need their own rollback.
    """

    async def get_db_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    return get_db_session


async def is_engine_available(engine: AsyncEngine) -> bool:
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except (OSError, SQLAlchemyError):
        return False
    return True
