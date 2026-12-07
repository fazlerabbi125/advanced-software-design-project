"""Events the booking service publishes for other services."""

from enum import StrEnum


class BookingEvent(StrEnum):
    CONFIRMED = "BookingConfirmed"
    CANCELLED = "BookingCancelled"
    WAITLIST_OFFERED = "WaitlistOffered"