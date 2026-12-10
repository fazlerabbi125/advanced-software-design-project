"""Column mixins every service's models use. Each service still declares its own ``Base``,
because each service has its own database and metadata."""

from datetime import datetime
from enum import Enum

from sqlalchemy import DateTime, func
from sqlalchemy.orm import Mapped, mapped_column

from shared.helpers import utc_now


class IdMixin:
    id: Mapped[int] = mapped_column(primary_key=True)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=utc_now,
        nullable=False,
    )


ASYNC_CASCADE = "save-update, merge, expunge, delete, delete-orphan"


def enum_values(enum_class: type[Enum]) -> list[str]:
    """Persist enum values rather than their Python member names."""
    return [str(member.value) for member in enum_class]
