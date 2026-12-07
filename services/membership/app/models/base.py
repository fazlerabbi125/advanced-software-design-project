from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase

from shared.models import ASYNC_CASCADE, IdMixin, TimestampMixin, enum_values


class Base(AsyncAttrs, DeclarativeBase):
    """Metadata for this service's own database only."""


__all__ = ["ASYNC_CASCADE", "Base", "IdMixin", "TimestampMixin", "enum_values"]
