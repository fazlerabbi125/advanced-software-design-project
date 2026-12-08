"""Booking service against a real, disposable PostgreSQL database.

BFS_TEST_DATABASE_URL=postgresql+asyncpg://... uv run python -m unittest discover -s tests -v
Each test creates and drops its own schema in that database (shared.testing).
Members and their memberships are not rows any more: a member is just an id, and their
membership is a snapshot held by FakeMemberships (the real service reads it from Redis).
"""

import asyncio
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.exceptions import AppError
from app.models import (
    Base,
    Booking,
    BookingResourceType,
    BookingStatus,
    TimetableSession,
    WaitlistEntry,
)
from app.modules.bookings.service import BookingService
from shared.testing import DatabaseTestCase
from tests.fakes import FakeMemberships
from tests.test_booking_eligibility import NOW, membership


class BookingServiceTests(DatabaseTestCase):
    metadata = Base.metadata

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.memberships = FakeMemberships()
        self.user_id = self.memberships.add(membership(limit=1))
        self.session_ids = {}
        self.clock = patch("app.modules.bookings.service.utc_now", return_value=NOW)
        self.now = self.clock.start()

    async def asyncTearDown(self):
        self.clock.stop()
        await super().asyncTearDown()

    def service(self, session):
        return BookingService(session, self.memberships)

    async def add_session(self, minutes=0, capacity=10):
        async with self.sessions() as session:
            starts_at = NOW + timedelta(days=1, minutes=minutes)
            timetable_session = TimetableSession(
                resource_name="Class",
                resource_type=BookingResourceType.CLASS,
                starts_at=starts_at,
                ends_at=starts_at + timedelta(minutes=45),
                capacity=capacity,
                allocated_count=0,
            )
            session.add(timetable_session)
            await session.commit()
            return timetable_session.id

    async def book(self, session_id, user_id=None):
        async with self.sessions() as session:
            # The service commits itself, including the waitlist place it keeps when the
            # session is full (it saves, then raises the conflict).
            return await self.service(session).create([], user_id or self.user_id, session_id)

    async def create(self, minutes=0):
        session_id = self.session_ids.get(minutes)
        if session_id is None:
            session_id = self.session_ids[minutes] = await self.add_session(minutes)
        return await self.book(session_id)

    async def add_member(self, email):
        return self.memberships.add(membership())

    async def allocated(self, session_id):
        async with self.sessions() as session:
            return (await session.get(TimetableSession, session_id)).allocated_count

    async def test_success_then_rejection_does_not_write(self):
        result = await self.create()
        self.assertEqual(result.status, BookingStatus.CONFIRMED)
        with self.assertRaises(AppError) as raised:
            await self.create()
        self.assertEqual(
            [item.code for item in raised.exception.failures], ["weekly_limit", "time_conflict"]
        )
        async with self.sessions() as session:
            self.assertEqual(len((await session.scalars(select(Booking))).all()), 1)

    async def test_concurrent_requests_cannot_exceed_weekly_limit(self):
        results = await asyncio.gather(self.create(), self.create(60), return_exceptions=True)
        self.assertEqual(sum(isinstance(item, Booking) for item in results), 1)
        failures = [item for item in results if isinstance(item, AppError)]
        self.assertEqual(len(failures), 1)
        self.assertEqual([item.code for item in failures[0].failures], ["weekly_limit"])

    async def test_cancelled_slot_can_be_rebooked(self):
        first = await self.create()
        async with self.sessions() as session:
            await self.service(session).cancel([], self.user_id, first.id)
            await session.commit()
        second = await self.create()
        self.assertEqual(first.id, second.id)
        self.assertEqual(second.status, BookingStatus.CONFIRMED)

    async def test_unknown_session_rejected(self):
        with self.assertRaises(AppError):
            await self.book(999_999)

    async def test_missing_membership_rejected(self):
        session_id = await self.add_session()
        with self.assertRaises(AppError) as raised:
            await self.book(session_id, uuid4())  # a member with no membership snapshot
        self.assertEqual([item.code for item in raised.exception.failures], ["membership_inactive"])

    async def test_booking_takes_a_place_and_cancelling_gives_it_back(self):
        session_id = await self.add_session()
        booking = await self.book(session_id)
        self.assertEqual(booking.timetable_session_id, session_id)
        self.assertEqual(await self.allocated(session_id), 1)
        async with self.sessions() as session:
            await self.service(session).cancel([], self.user_id, booking.id)
            await session.commit()
        self.assertEqual(await self.allocated(session_id), 0)

    async def test_full_session_puts_member_on_waiting_list(self):
        session_id = await self.add_session(capacity=1)
        await self.book(session_id)
        other = await self.add_member("other@example.test")
        with self.assertRaises(AppError) as raised:
            await self.book(session_id, other)
        self.assertEqual(raised.exception.position, 1)
        # Trying again does not add a second waiting-list entry.
        with self.assertRaises(AppError):
            await self.book(session_id, other)
        async with self.sessions() as session:
            entries = (await session.scalars(select(WaitlistEntry))).all()
            self.assertEqual(
                [(item.session_id, item.user_id) for item in entries], [(session_id, other)]
            )
        self.assertEqual(await self.allocated(session_id), 1)

    async def test_last_place_cannot_be_taken_twice(self):
        session_id = await self.add_session(capacity=1)
        first = await self.add_member("first@example.test")
        second = await self.add_member("second@example.test")
        results = await asyncio.gather(
            self.book(session_id, first), self.book(session_id, second), return_exceptions=True
        )
        self.assertEqual(sum(isinstance(item, Booking) for item in results), 1)
        self.assertEqual(sum(isinstance(item, AppError) for item in results), 1)
        self.assertEqual(await self.allocated(session_id), 1)

    async def test_check_in_only_once(self):
        booking = await self.create()
        self.now.return_value = booking.starts_at  # the class is starting
        async with self.sessions() as session:
            checked_in = await self.service(session).check_in(self.user_id, booking.id)
            await session.commit()
        self.assertEqual(checked_in.status, BookingStatus.CHECKED_IN)
        async with self.sessions() as session:
            with self.assertRaises(AppError):
                await self.service(session).check_in(self.user_id, booking.id)
            with self.assertRaises(AppError):
                await self.service(session).cancel([], self.user_id, booking.id)

    async def test_check_in_refused_outside_the_window(self):
        booking = await self.create()
        async with self.sessions() as session:
            # The database stamps created_at with the real time; use the test clock's time.
            row = await session.get(Booking, booking.id)
            row.created_at = NOW
            await session.commit()
        self.now.return_value = booking.starts_at - timedelta(hours=1)
        async with self.sessions() as session:
            with self.assertRaisesRegex(AppError, "check-in opens at"):
                await self.service(session).check_in(self.user_id, booking.id)
        self.now.return_value = booking.starts_at + timedelta(minutes=30)
        async with self.sessions() as session:
            with self.assertRaisesRegex(AppError, "check-in has closed"):
                await self.service(session).check_in(self.user_id, booking.id)
        async with self.sessions() as session:
            unchanged = await session.get(Booking, booking.id)
            self.assertEqual(unchanged.status, BookingStatus.CONFIRMED)
