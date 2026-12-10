from sqlalchemy.ext.asyncio import AsyncSession


class BaseService:
    """Parent class for service classes; holds the request's database session.

    Providers build services from ``DbSessionDep``, which FastAPI caches per request, so every
    service in one request shares one session. ``commit=False`` only flushes, letting the caller
    commit dependent steps together; if a later step fails, none of them is kept.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save(self, *, commit: bool = True) -> None:
        """Commit (default) or flush; roll back and re-raise if the database rejects it."""
        try:
            if commit:
                await self.session.commit()
            else:
                await self.session.flush()
        except Exception:
            await self.session.rollback()
            raise
