from sqlalchemy.ext.asyncio import AsyncSession


class BaseService:
    """Parent class for service classes that change data.

    Every service used in one request shares the same ``AsyncSession`` (FastAPI caches the
    session dependency per request). So a public method that changes data ends with
    ``await self.save(session, commit=commit)``:

    - ``commit=True`` (the default) ends the unit of work and makes the changes permanent.
    - ``commit=False`` only flushes, so a caller that chains dependent steps can commit them
      together at the end. If a later step fails, nothing from the earlier steps is kept.
    """

    async def save(self, session: AsyncSession, *, commit: bool = True) -> None:
        """Commit (default) or flush; roll back and re-raise if the database rejects it."""
        try:
            if commit:
                await session.commit()
            else:
                await session.flush()
        except Exception:
            await session.rollback()
            raise
