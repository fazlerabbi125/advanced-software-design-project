from collections.abc import Sequence
from datetime import datetime, timedelta
from http import HTTPStatus
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AppError
from app.models.auth import User
from app.models.bookings import (
    Booking,
    BookingResourceType,
    BookingStatus,
    WaitlistEntry,
    WaitlistStatus,
)
from app.models.facilities import EquipmentUnit
from app.models.notifications import NotificationType
from app.models.timetable_sessions import TimetableSession
from app.modules.bookings.builder import BookingContextBuilder
from app.modules.bookings.eligibility import (
    DEFAULT_RULES,
    BookingContext,
    FutureSessionRule,
    build_eligibility_chain,
)
from app.modules.memberships.service import MembershipService
from app.modules.notifications.service import NotificationEvent, NotificationObserver
from app.shared.constants import (
    CHECK_IN_GRACE_MINUTES,
    CHECK_IN_OPENS_MINUTES,
    POOL_OFFER_CUTOFF_MINUTES,
    WAITLIST_OFFER_MINUTES,
)
from app.shared.helpers import utc_now
from app.shared.pagination import (
    CursorDirection,
    CursorMeta,
    CursorParams,
    CursorResult,
    encode_cursor,
)
from shared.base_service import BaseService


def offer_deadline(offered_at: datetime, timetable_session: TimetableSession) -> datetime:
    """When a waitlist offer made at offered_at stops being open."""
    if timetable_session.resource_type in (BookingResourceType.POOL, BookingResourceType.EQUIPMENT):
        latest = timetable_session.ends_at - timedelta(minutes=POOL_OFFER_CUTOFF_MINUTES)
    else:
        latest = timetable_session.starts_at
    return min(offered_at + timedelta(minutes=WAITLIST_OFFER_MINUTES), latest)


def check_in_deadline(booking: Booking) -> datetime:
    """When a confirmed booking that has not been checked in becomes a no-show."""
    # A booking made after the start still gets the full grace period from when it was made.
    deadline = max(booking.starts_at, booking.created_at) + timedelta(
        minutes=CHECK_IN_GRACE_MINUTES
    )
    return min(deadline, booking.ends_at) if booking.ends_at is not None else deadline


def check_in_opens_at(booking: Booking) -> datetime:
    """The earliest moment the member can check in to a booked session."""
    return booking.starts_at - timedelta(minutes=CHECK_IN_OPENS_MINUTES)


def check_in_problem(booking: Booking, now: datetime) -> str | None:
    """Why the booking cannot be checked in at now, or None if it can.

    Check-in closes at the same deadline the no-show job uses, so a booking is never
    both too late to check in and not yet a no-show.
    """
    if booking.status != BookingStatus.CONFIRMED:
        return "only a confirmed booking can be checked in"
    opens_at = check_in_opens_at(booking)
    if now < opens_at:
        return (
            f"check-in opens at {opens_at:%Y-%m-%d %H:%M} UTC, "
            f"{CHECK_IN_OPENS_MINUTES} minutes before the session starts"
        )
    if now >= check_in_deadline(booking):
        return "check-in has closed for this booking"
    return None


def _same_slot(bookings: Sequence[Booking], timetable_session: TimetableSession) -> Booking | None:
    """The member's booking (in any status) for the same resource and start time, if any."""
    for booking in bookings:
        if (
            booking.resource_name == timetable_session.resource_name
            and booking.starts_at == timetable_session.starts_at
        ):
            return booking
    return None


class BookingService(BaseService):
    def __init__(
        self,
        memberships: MembershipService,
        notifications: NotificationObserver | None = None,
    ) -> None:
        self.memberships = memberships
        self.notifications = notifications

    async def create(
        self,
        session: AsyncSession,
        pending_notifications: list,
        user_id: UUID,
        timetable_session_id: int,
        *,
        commit: bool = True,
    ) -> Booking:
        timetable_session = await self._lock_session(session, timetable_session_id)
        await self._ensure_unit_in_service(session, timetable_session)
        await self._lock_member(session, user_id)
        context = await self._build_context(session, user_id, timetable_session)
        await self._ensure_eligible(context)
        # Only eligible members reach the waiting list.
        if timetable_session.is_full:
            position = await self._join_session_waitlist(session, user_id, timetable_session_id)
            # The waitlist place is kept even though the booking itself is refused.
            await self.save(session, commit=commit)
            raise AppError(
                f"this session is full, you are number {position} on the waiting list",
                HTTPStatus.CONFLICT,
                {"position": position},
            )
        booking = await self._booking_row(session, user_id, timetable_session, context.bookings)
        self._confirm(booking, timetable_session)
        await self._record_booking(
            session, pending_notifications, booking, NotificationType.BOOKING_CONFIRMED
        )
        await self.save(session, commit=commit)
        return booking

    async def _lock_session(self, session: AsyncSession, session_id: int) -> TimetableSession:
        """Lock the timetable session so two members cannot take the last place together."""
        timetable_session = await session.scalar(
            select(TimetableSession).where(TimetableSession.id == session_id).with_for_update()
        )
        if timetable_session is None:
            raise AppError("session was not found", HTTPStatus.NOT_FOUND)
        return timetable_session

    async def _ensure_unit_in_service(
        self, session: AsyncSession, timetable_session: TimetableSession
    ) -> None:
        """An equipment slot whose unit is out of service cannot be booked until repaired."""
        if timetable_session.equipment_unit_id is None:
            return
        in_service = await session.scalar(
            select(EquipmentUnit.in_service).where(
                EquipmentUnit.id == timetable_session.equipment_unit_id
            )
        )
        if not in_service:
            raise AppError("this equipment is out of service", HTTPStatus.CONFLICT)

    async def _lock_member(self, session: AsyncSession, user_id: UUID) -> None:
        """Serialize this member's eligibility check and write, including membership changes."""
        await session.execute(select(User.id).where(User.id == user_id).with_for_update())

    async def _build_context(
        self, session: AsyncSession, user_id: UUID, timetable_session: TimetableSession
    ) -> BookingContext:
        builder = BookingContextBuilder(session, user_id, utc_now())
        builder.with_session(timetable_session)
        await builder.with_membership(self.memberships)
        await builder.with_weekly_bookings()
        await builder.with_no_show_penalties()
        await builder.with_equipment_usage()
        return builder.build()

    async def _ensure_eligible(self, context: BookingContext) -> None:
        failures = build_eligibility_chain().handle(context)
        if failures:
            raise AppError(
                "booking eligibility failed",
                HTTPStatus.UNPROCESSABLE_ENTITY,
                failures,
            )

    async def _booking_row(
        self,
        session: AsyncSession,
        user_id: UUID,
        timetable_session: TimetableSession,
        bookings: Sequence[Booking],
    ) -> Booking:
        """Return the member's cancelled row for this slot to reuse, or a new row.

        The bookings unique constraint includes cancelled rows, so rebooking a cancelled
        session must reuse that row instead of inserting a duplicate.
        """
        existing = _same_slot(bookings, timetable_session)
        if existing is None:
            booking = Booking(user_id=user_id)
            session.add(booking)
            return booking
        if existing.status != BookingStatus.CANCELLED:
            raise AppError("you already have a booking for this session", HTTPStatus.CONFLICT)
        # The check-in deadline counts from when the booking was made, so a reused row must
        # count from now. Otherwise a place accepted late is a no-show straight away.
        existing.created_at = utc_now()
        return existing

    @staticmethod
    def _confirm(booking: Booking, timetable_session: TimetableSession) -> None:
        """Copy the session details onto the booking and take one place."""
        booking.timetable_session_id = timetable_session.id
        booking.resource_name = timetable_session.resource_name
        booking.resource_type = timetable_session.resource_type
        booking.starts_at = timetable_session.starts_at
        booking.ends_at = timetable_session.ends_at
        booking.status = BookingStatus.CONFIRMED
        timetable_session.allocated_count += 1

    async def release_places(
        self,
        session: AsyncSession,
        pending_notifications: list,
        timetable_session: TimetableSession,
        count: int,
        now: datetime,
    ) -> None:
        """Give back places on a locked session and offer each to the next waiting member.

        Always one step of a larger change (a cancellation, an expired offer, a no-show), so
        it only flushes and the calling method or job commits. An offered place stays
        allocated, so it is held for that member until they accept it or the offer expires.
        """
        timetable_session.allocated_count = max(timetable_session.allocated_count - count, 0)
        for _ in range(count):
            if (
                await self._offer_next_place(session, pending_notifications, timetable_session, now)
                is None
            ):
                break

    async def _offer_next_place(
        self,
        session: AsyncSession,
        pending_notifications: list,
        timetable_session: TimetableSession,
        now: datetime,
    ) -> WaitlistEntry | None:
        if timetable_session.is_full:
            return None
        if offer_deadline(now, timetable_session) <= now:
            return None  # Too late for anyone to take up an offer.
        entry = await session.scalar(
            select(WaitlistEntry)
            .where(
                WaitlistEntry.session_id == timetable_session.id,
                WaitlistEntry.status == WaitlistStatus.WAITING,
            )
            .order_by(WaitlistEntry.id)
            .limit(1)
            .with_for_update()
        )
        if entry is None:
            return None
        entry.status = WaitlistStatus.OFFERED
        entry.offered_at = now
        timetable_session.allocated_count += 1
        await self.save(session, commit=False)
        await self._record(
            session,
            pending_notifications,
            entry.user_id,
            NotificationType.WAITLIST_OFFER_CREATED,
            {
                "waitlist_entry_id": entry.id,
                "timetable_session_id": timetable_session.id,
                "resource_name": timetable_session.resource_name,
                "starts_at": timetable_session.starts_at.isoformat(),
                "offer_expires_at": offer_deadline(now, timetable_session).isoformat(),
            },
        )
        return entry

    async def accept_offer(
        self,
        session: AsyncSession,
        pending_notifications: list,
        user_id: UUID,
        entry_id: int,
        *,
        commit: bool = True,
    ) -> Booking:
        """Turn the member's open waitlist offer into a confirmed booking.

        Eligibility is checked again. If the member no longer qualifies, the offer ends,
        the place goes to the next waiting member and the reasons are raised.
        """
        session_id = await session.scalar(
            select(WaitlistEntry.session_id).where(
                WaitlistEntry.id == entry_id, WaitlistEntry.user_id == user_id
            )
        )
        if session_id is None:
            raise AppError("waitlist entry was not found", HTTPStatus.NOT_FOUND)
        # Lock the session before the entry, in the same order as the other writers.
        timetable_session = await self._lock_session(session, session_id)
        entry = await session.scalar(
            select(WaitlistEntry)
            .where(WaitlistEntry.id == entry_id, WaitlistEntry.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if entry is None:
            # Removed between the first lookup and the lock (e.g. the member rejoined).
            raise AppError("waitlist entry was not found", HTTPStatus.NOT_FOUND)
        now = utc_now()
        if (
            entry.status != WaitlistStatus.OFFERED
            or entry.offered_at is None
            or offer_deadline(entry.offered_at, timetable_session) <= now
        ):
            raise AppError("there is no open offer on this waitlist entry", HTTPStatus.CONFLICT)
        await self._lock_member(session, user_id)
        context = await self._build_context(session, user_id, timetable_session)
        rules = tuple(rule for rule in DEFAULT_RULES if rule is not FutureSessionRule)
        failures = build_eligibility_chain(rules).handle(context)
        if failures:
            # Keep the expired offer and the offer to the next member, then report why.
            entry.status = WaitlistStatus.EXPIRED
            await self.release_places(session, pending_notifications, timetable_session, 1, now)
            await self.save(session, commit=commit)
            raise AppError(
                "booking eligibility failed",
                HTTPStatus.UNPROCESSABLE_ENTITY,
                {"failures": failures},
            )

        booking = await self._booking_row(session, user_id, timetable_session, context.bookings)
        # The place was held for this member when the offer was made; hand it over
        # rather than take a second one.
        timetable_session.allocated_count -= 1
        self._confirm(booking, timetable_session)
        entry.status = WaitlistStatus.ACCEPTED
        await self._record_booking(
            session, pending_notifications, booking, NotificationType.BOOKING_CONFIRMED
        )
        await self.save(session, commit=commit)
        return booking

    async def list_waitlist_for_user(
        self, session: AsyncSession, user_id: UUID, params: CursorParams
    ) -> CursorResult[WaitlistEntry]:
        statement = select(WaitlistEntry).where(WaitlistEntry.user_id == user_id)
        if params.values:
            if len(params.values) != 1:
                raise AppError("cursor is invalid", HTTPStatus.UNPROCESSABLE_ENTITY)
            try:
                entry_id = int(params.values[0])
            except (TypeError, ValueError) as error:
                raise AppError("cursor is invalid", HTTPStatus.UNPROCESSABLE_ENTITY) from error
            if params.direction == CursorDirection.NEXT:
                statement = statement.where(WaitlistEntry.id < entry_id).order_by(
                    WaitlistEntry.id.desc()
                )
            else:
                statement = statement.where(WaitlistEntry.id > entry_id).order_by(WaitlistEntry.id)
        elif params.direction == CursorDirection.PREVIOUS:
            raise AppError(
                "cursor is required for previous navigation", HTTPStatus.UNPROCESSABLE_ENTITY
            )
        else:
            statement = statement.order_by(WaitlistEntry.id.desc())
        statement = statement.options(selectinload(WaitlistEntry.session))
        rows = list((await session.scalars(statement.limit(params.limit + 1))).all())
        has_more = len(rows) > params.limit
        items = rows[: params.limit]
        if params.direction == CursorDirection.PREVIOUS:
            items.reverse()
        has_next = (
            has_more if params.direction == CursorDirection.NEXT else params.cursor is not None
        )
        has_previous = (
            params.cursor is not None if params.direction == CursorDirection.NEXT else has_more
        )
        return CursorResult(
            items=items,
            meta=CursorMeta(
                limit=params.limit,
                next_cursor=encode_cursor(items[-1].id) if has_next and items else None,
                previous_cursor=encode_cursor(items[0].id) if has_previous and items else None,
                has_next=has_next,
                has_previous=has_previous,
            ),
        )

    async def _join_session_waitlist(
        self, session: AsyncSession, user_id: UUID, session_id: int
    ) -> int:
        """Add the member to the session's waiting list (once) and return their position."""
        entry = await session.scalar(
            select(WaitlistEntry).where(
                WaitlistEntry.session_id == session_id, WaitlistEntry.user_id == user_id
            )
        )
        if entry is not None and entry.status == WaitlistStatus.OFFERED:
            raise AppError(
                "a place is already being held for you; accept your waitlist offer instead",
                HTTPStatus.CONFLICT,
            )
        if entry is not None and entry.status in (WaitlistStatus.EXPIRED, WaitlistStatus.ACCEPTED):
            # A member whose offer lapsed (or whose accepted place was later given up) joins
            # again at the back of the list, with a new entry.
            await session.delete(entry)
            await self.save(session, commit=False)
            entry = None
        if entry is None:
            entry = WaitlistEntry(
                session_id=session_id, user_id=user_id, status=WaitlistStatus.WAITING
            )
            session.add(entry)
            await self.save(session, commit=False)
        position = await session.scalar(
            select(func.count(WaitlistEntry.id)).where(
                WaitlistEntry.session_id == session_id,
                WaitlistEntry.status == WaitlistStatus.WAITING,
                WaitlistEntry.id <= entry.id,
            )
        )
        return position or 0

    async def list_for_user(
        self, session: AsyncSession, user_id: UUID, params: CursorParams
    ) -> CursorResult[Booking]:
        statement = select(Booking).where(Booking.user_id == user_id)
        if params.values:
            if len(params.values) != 2 or not isinstance(params.values[0], str):
                raise AppError("cursor is invalid", HTTPStatus.UNPROCESSABLE_ENTITY)
            try:
                starts_at = datetime.fromisoformat(params.values[0])
                booking_id = int(params.values[1])
            except (TypeError, ValueError) as error:
                raise AppError("cursor is invalid", HTTPStatus.UNPROCESSABLE_ENTITY) from error
            if params.direction == CursorDirection.NEXT:
                statement = statement.where(
                    (Booking.starts_at < starts_at)
                    | ((Booking.starts_at == starts_at) & (Booking.id < booking_id))
                ).order_by(Booking.starts_at.desc(), Booking.id.desc())
            else:
                statement = statement.where(
                    (Booking.starts_at > starts_at)
                    | ((Booking.starts_at == starts_at) & (Booking.id > booking_id))
                ).order_by(Booking.starts_at, Booking.id)
        elif params.direction == CursorDirection.PREVIOUS:
            raise AppError(
                "cursor is required for previous navigation", HTTPStatus.UNPROCESSABLE_ENTITY
            )
        else:
            statement = statement.order_by(Booking.starts_at.desc(), Booking.id.desc())
        rows = list((await session.scalars(statement.limit(params.limit + 1))).all())
        has_more = len(rows) > params.limit
        items = rows[: params.limit]
        if params.direction == CursorDirection.PREVIOUS:
            items.reverse()
        has_next = (
            has_more if params.direction == CursorDirection.NEXT else params.cursor is not None
        )
        has_previous = (
            params.cursor is not None if params.direction == CursorDirection.NEXT else has_more
        )
        return CursorResult(
            items=items,
            meta=CursorMeta(
                limit=params.limit,
                next_cursor=(
                    encode_cursor(items[-1].starts_at.isoformat(), items[-1].id)
                    if has_next and items
                    else None
                ),
                previous_cursor=(
                    encode_cursor(items[0].starts_at.isoformat(), items[0].id)
                    if has_previous and items
                    else None
                ),
                has_next=has_next,
                has_previous=has_previous,
            ),
        )

    async def _locked_owned_booking(
        self, session: AsyncSession, user_id: UUID, booking_id: int
    ) -> Booking:
        booking = await session.scalar(
            select(Booking)
            .where(Booking.id == booking_id, Booking.user_id == user_id)
            .with_for_update()
        )
        if booking is None:
            raise AppError("booking was not found", HTTPStatus.NOT_FOUND)
        return booking

    async def cancel(
        self,
        session: AsyncSession,
        pending_notifications: list,
        user_id: UUID,
        booking_id: int,
        *,
        commit: bool = True,
    ) -> Booking:
        timetable_session_id = await session.scalar(
            select(Booking.timetable_session_id).where(
                Booking.id == booking_id, Booking.user_id == user_id
            )
        )
        timetable_session = None
        if timetable_session_id is not None:
            timetable_session = await session.scalar(
                select(TimetableSession)
                .where(TimetableSession.id == timetable_session_id)
                .with_for_update()
            )
        booking = await self._locked_owned_booking(session, user_id, booking_id)
        if booking.status != BookingStatus.CONFIRMED:
            message = f"a {booking.status.value} booking cannot be cancelled"
            raise AppError(message, HTTPStatus.CONFLICT)
        now = utc_now()
        if booking.starts_at <= now:
            # Members cancel before the session starts; afterwards the booking is either
            # checked in or becomes a no-show (otherwise cancelling late dodges the penalty).
            raise AppError(
                "a booking cannot be cancelled once the session has started", HTTPStatus.CONFLICT
            )
        if timetable_session is not None:
            await self.release_places(session, pending_notifications, timetable_session, 1, now)
        booking.status = BookingStatus.CANCELLED
        await self._record_booking(
            session, pending_notifications, booking, NotificationType.BOOKING_CANCELLED
        )
        await self.save(session, commit=commit)
        return booking

    async def check_in(
        self, session: AsyncSession, user_id: UUID, booking_id: int, *, commit: bool = True
    ) -> Booking:
        booking = await self._locked_owned_booking(session, user_id, booking_id)
        problem = check_in_problem(booking, utc_now())
        if problem is not None:
            raise AppError(problem, HTTPStatus.CONFLICT)
        booking.status = BookingStatus.CHECKED_IN
        await self.save(session, commit=commit)
        return booking

    async def _record_booking(
        self,
        session: AsyncSession,
        pending_notifications: list,
        booking: Booking,
        event_type: NotificationType,
    ) -> None:
        # Flush so booking.id exists for the notification; the calling method commits.
        await self.save(session, commit=False)
        await self._record(
            session,
            pending_notifications,
            booking.user_id,
            event_type,
            {
                "booking_id": booking.id,
                "timetable_session_id": booking.timetable_session_id,
                "resource_name": booking.resource_name,
                "resource_type": booking.resource_type.value,
                "starts_at": booking.starts_at.isoformat(),
            },
        )

    async def _record(
        self,
        session: AsyncSession,
        pending_notifications: list,
        user_id: UUID,
        event_type: NotificationType,
        payload: dict[str, object],
    ) -> None:
        if self.notifications is not None:
            await self.notifications.observe(
                session,
                pending_notifications,
                NotificationEvent(user_id=user_id, event_type=event_type, payload=payload),
            )
