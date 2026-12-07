"""Booking reads membership through the membership service's Redis snapshot."""

import unittest
from dataclasses import replace
from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx

from app.core.exceptions import AppError
from app.modules.bookings.memberships import MembershipReader
from tests.test_booking_eligibility import membership

GET_MEMBERSHIP = "app.modules.bookings.memberships.get_membership"


class MembershipReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_the_members_snapshot(self) -> None:
        member = membership()
        with patch(GET_MEMBERSHIP, AsyncMock(return_value=member)) as get_membership:
            result = await MembershipReader(MagicMock()).current(member.user_id)
        self.assertIs(result, member)
        self.assertEqual(get_membership.await_args.args[2], member.user_id)

    async def test_member_without_a_membership_gets_none(self) -> None:
        empty = replace(membership(), membership_id=None, plan_id=None, plan=None, status="none")
        with patch(GET_MEMBERSHIP, AsyncMock(return_value=empty)):
            self.assertIsNone(await MembershipReader(MagicMock()).current(uuid4()))

    async def test_membership_service_unreachable_is_a_503(self) -> None:
        failing = AsyncMock(side_effect=httpx.ConnectError("membership is down"))
        with patch(GET_MEMBERSHIP, failing), self.assertRaises(AppError) as raised:
            await MembershipReader(MagicMock()).current(uuid4())
        self.assertEqual(raised.exception.status_code, HTTPStatus.SERVICE_UNAVAILABLE)


if __name__ == "__main__":
    unittest.main()
