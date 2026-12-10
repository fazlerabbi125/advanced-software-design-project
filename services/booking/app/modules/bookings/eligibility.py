"""Collecting Chain of Responsibility: each handler checks, then forwards.

Handlers are side-effect free. The service loads one snapshot and owns locking and
persistence. Add a rule by implementing check() and registering it in DEFAULT_RULES.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from app.models.bookings import Booking, BookingResourceType, BookingStatus
from app.shared.constants import (
    MAX_EQUIPMENT_SLOTS_PER_TYPE_PER_DAY,
    NO_SHOW_PENALTY_DAYS,
    NO_SHOW_PENALTY_LIMIT,
)
from shared.snapshots import MembershipSnapshot


class MembershipEntitlement(StrEnum):
    """Entitlement names exactly as the membership service writes them in its snapshot.

    Booking keeps its own copy of the few names it checks instead of importing
    membership's model, so the two services share only these string values.
    """

    GYM_FLOOR_ACCESS = "gym_floor_access"
    CLASS_BOOKING = "class_booking"
    POOL_BOOKING = "pool_booking"
    PERSONAL_TRAINING = "personal_training"


REQUIRED_ENTITLEMENTS = {
    BookingResourceType.CLASS: MembershipEntitlement.CLASS_BOOKING,
    BookingResourceType.POOL: MembershipEntitlement.POOL_BOOKING,
    BookingResourceType.PERSONAL_TRAINING: MembershipEntitlement.PERSONAL_TRAINING,
    # Every plan includes the gym floor, and with it the equipment there.
    BookingResourceType.EQUIPMENT: MembershipEntitlement.GYM_FLOOR_ACCESS,
}


@dataclass(frozen=True)
class EligibilityFailure:
    code: str
    message: str


@dataclass(frozen=True)
class BookingContext:
    now: datetime
    starts_at: datetime
    resource_type: BookingResourceType
    membership: MembershipSnapshot | None
    bookings: Sequence[Booking]
    has_unresolved_no_shows: bool = False
    # Equipment slots only: how many slots of this equipment type the member already
    # holds on the session's day.
    equipment_slots_that_day: int = 0


def week_bounds(starts_at: datetime) -> tuple[datetime, datetime]:
    """The requested session's Monday–Sunday week, in UTC."""
    start = starts_at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    start -= timedelta(days=start.weekday())
    return start, start + timedelta(days=7)


class EligibilityRule(ABC):
    def __init__(self, successor: EligibilityRule | None = None) -> None:
        self.successor = successor

    def handle(self, context: BookingContext) -> list[EligibilityFailure]:
        failure = self.check(context)
        failures = [failure] if failure is not None else []
        if self.successor is not None:
            failures.extend(self.successor.handle(context))
        return failures

    @abstractmethod
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        """Return this rule's failure, or None; never stop subsequent checks."""


class FutureSessionRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        if context.starts_at <= context.now:
            return EligibilityFailure("session_started", "booking must be in the future")
        return None


class ActiveMembershipRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        membership = context.membership
        if (
            membership is None
            or not membership.is_active_on(context.now.date())
            or not membership.is_active_on(context.starts_at.date())
        ):
            return EligibilityFailure(
                "membership_inactive", "an active membership covering the session is required"
            )
        return None


class EntitlementRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        if context.membership is None:
            return None  # No plan to evaluate; ActiveMembershipRule reports the missing membership.
        plan = context.membership.plan
        entitlements = plan.entitlements if plan is not None else frozenset()
        if REQUIRED_ENTITLEMENTS[context.resource_type] not in entitlements:
            return EligibilityFailure(
                "plan_entitlement", "your membership plan does not allow this booking type"
            )
        return None


class BookingWindowRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        if context.membership is None or context.membership.plan is None:
            return None
        days = context.membership.plan.booking_window_days
        if context.starts_at > context.now + timedelta(days=days):
            return EligibilityFailure("booking_window", f"booking is outside the {days}-day window")
        return None


class WeeklyLimitRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        if context.membership is None or context.membership.plan is None:
            return None
        start, end = week_bounds(context.starts_at)
        count = sum(
            booking.status != BookingStatus.CANCELLED and start <= booking.starts_at < end
            for booking in context.bookings
        )
        limit = context.membership.plan.weekly_booking_limit
        if count >= limit:
            return EligibilityFailure("weekly_limit", f"weekly booking limit of {limit} reached")
        return None


class SameStartRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        # Checked-in and no-show bookings still used the slot, so only cancelled ones are free.
        if any(
            booking.status != BookingStatus.CANCELLED and booking.starts_at == context.starts_at
            for booking in context.bookings
        ):
            return EligibilityFailure("time_conflict", "you already have a booking at this time")
        return None


class NoShowPenaltyRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        if context.has_unresolved_no_shows:
            return EligibilityFailure(
                "no_show_penalty",
                f"bookings are paused after {NO_SHOW_PENALTY_LIMIT} missed sessions "
                f"in the last {NO_SHOW_PENALTY_DAYS} days",
            )
        return None


class EquipmentDailyCapRule(EligibilityRule):
    def check(self, context: BookingContext) -> EligibilityFailure | None:
        if (
            context.resource_type == BookingResourceType.EQUIPMENT
            and context.equipment_slots_that_day >= MAX_EQUIPMENT_SLOTS_PER_TYPE_PER_DAY
        ):
            return EligibilityFailure(
                "equipment_daily_cap",
                f"you can book {MAX_EQUIPMENT_SLOTS_PER_TYPE_PER_DAY} slots of this equipment "
                "type per day",
            )
        return None


DEFAULT_RULES = (
    FutureSessionRule,
    ActiveMembershipRule,
    EntitlementRule,
    BookingWindowRule,
    WeeklyLimitRule,
    SameStartRule,
    EquipmentDailyCapRule,
    NoShowPenaltyRule,
)


def build_eligibility_chain(
    rules: Sequence[type[EligibilityRule]] = DEFAULT_RULES,
) -> EligibilityRule:
    if not rules:
        raise ValueError("the eligibility chain must contain at least one rule")
    successor = None
    for rule in reversed(rules):
        successor = rule(successor)
    return successor
