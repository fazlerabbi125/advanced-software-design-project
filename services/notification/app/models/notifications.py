from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, enum_values
from app.shared.constants import NOTIFICATION_TYPE_MAX_LENGTH


class NotificationType(StrEnum):
    BOOKING_CONFIRMED = "booking.confirmed"
    BOOKING_CANCELLED = "booking.cancelled"
    WAITLIST_OFFER_CREATED = "waitlist.offer_created"
    MEMBERSHIP_PAYMENT_CONFIRMED = "membership.payment_confirmed"
    MEMBERSHIP_CANCELLED = "membership.cancelled"
    MEMBERSHIP_RENEWED = "membership.renewed"


class Notification(Base, IdMixin, TimestampMixin):
    __tablename__ = "notifications"
    __table_args__ = (
        sa.Index("ix_notifications_user_unread_created", "user_id", "is_read", "created_at"),
    )

    # The member's id from the identity service. Not a foreign key: users live in identity's
    # own database.
    user_id: Mapped[UUID] = mapped_column(sa.Uuid(as_uuid=True), index=True)
    # Id of the event this notification came from. Unique, so an event delivered twice by the
    # stream creates one notification only.
    source_event_id: Mapped[str] = mapped_column(sa.String(64), unique=True)
    event_type: Mapped[NotificationType] = mapped_column(
        sa.Enum(
            NotificationType,
            name="notification_type",
            native_enum=False,
            create_constraint=True,
            values_callable=enum_values,
            length=NOTIFICATION_TYPE_MAX_LENGTH,
        )
    )
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON)
    is_read: Mapped[bool] = mapped_column(default=False, server_default=sa.false(), index=True)
    read_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
