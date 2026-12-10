"""Import every model so Alembic sees all of booking's tables."""

from app.models.base import Base
from app.models.bookings import (
    Booking,
    BookingResourceType,
    BookingStatus,
    WaitlistEntry,
    WaitlistStatus,
)
from app.models.equipment_units import EquipmentUnit
from app.models.timetable_sessions import TimetableSession

__all__ = [
    "Base",
    "Booking",
    "BookingResourceType",
    "BookingStatus",
    "EquipmentUnit",
    "TimetableSession",
    "WaitlistEntry",
    "WaitlistStatus",
]
