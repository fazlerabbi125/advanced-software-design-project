"""Import every model so Alembic sees all of access's tables."""

from app.models.access import (
    AccessEvent,
    AccessLog,
    AccessZone,
    DeniedAccessAttempt,
    DeniedAccessReason,
)
from app.models.base import Base

__all__ = [
    "AccessEvent",
    "AccessLog",
    "AccessZone",
    "Base",
    "DeniedAccessAttempt",
    "DeniedAccessReason",
]
