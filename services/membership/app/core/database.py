from app.core.config import get_settings
from shared.database import (
    create_engine,
    create_session_factory,
    is_engine_available,
    session_dependency,
)

settings = get_settings()
engine = create_engine(settings.sqlalchemy_url, echo=settings.enable_debug)
session_factory = create_session_factory(engine)
get_db_session = session_dependency(session_factory)


async def close_db_engine() -> None:
    await engine.dispose()


async def is_db_available() -> bool:
    return await is_engine_available(engine)
