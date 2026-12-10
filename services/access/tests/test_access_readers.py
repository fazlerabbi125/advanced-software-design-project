"""Access reads identity and membership through their Redis snapshots (shared.snapshots)."""

import unittest
from datetime import date, timedelta
from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx

import tests  # noqa: F401  (sets test-only settings before app modules are imported)
from app.core.exceptions import AppError
from app.modules.access.readers import IdentityReader, MembershipEntitlement, MembershipReader
from shared.snapshots import IdentitySnapshot, MembershipSnapshot, PlanSnapshot

READERS = "app.modules.access.readers"
TODAY = date.today()


def membership(entitlements=("gym_floor_access",), status="active"):
    return MembershipSnapshot(
        user_id=uuid4(),
        membership_id=1,
        plan_id=1,
        status=status,
        starts_on=TODAY - timedelta(days=1),
        ends_on=TODAY + timedelta(days=30),
        plan=PlanSnapshot(
            plan_id=1,
            name="Standard",
            is_active=True,
            booking_window_days=3,
            weekly_booking_limit=5,
            entitlements=frozenset(entitlements),
        ),
    )


class IdentityReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_active_and_disabled_accounts(self):
        user_id = uuid4()
        for active in (True, False):
            snapshot = IdentitySnapshot(user_id, active, "member")
            with (
                self.subTest(active=active),
                patch(f"{READERS}.get_identity_user", AsyncMock(return_value=snapshot)),
            ):
                self.assertIs(await IdentityReader(MagicMock()).is_active(user_id), active)

    async def test_unknown_user_is_not_active(self):
        with patch(f"{READERS}.get_identity_user", AsyncMock(return_value=None)):
            self.assertFalse(await IdentityReader(MagicMock()).is_active(uuid4()))

    async def test_template_lookup(self):
        template_id, user_id = uuid4(), uuid4()
        lookup = AsyncMock(return_value=user_id)
        with patch(f"{READERS}.get_user_id_for_template", lookup):
            self.assertEqual(
                await IdentityReader(MagicMock()).user_for_template(template_id), user_id
            )
        self.assertEqual(lookup.await_args.args[2], template_id)

    async def test_identity_unreachable_is_a_503(self):
        failing = AsyncMock(side_effect=httpx.ConnectError("identity is down"))
        with patch(f"{READERS}.get_identity_user", failing), self.assertRaises(AppError) as raised:
            await IdentityReader(MagicMock()).is_active(uuid4())
        self.assertEqual(raised.exception.status_code, HTTPStatus.SERVICE_UNAVAILABLE)


class MembershipReaderTests(unittest.IsolatedAsyncioTestCase):
    async def check(self, snapshot, entitlement):
        with patch(f"{READERS}.get_membership", AsyncMock(return_value=snapshot)):
            return await MembershipReader(MagicMock()).has_entitlement(uuid4(), entitlement)

    async def test_entitlement_in_the_plan(self):
        self.assertTrue(await self.check(membership(), MembershipEntitlement.GYM_FLOOR_ACCESS))
        self.assertFalse(await self.check(membership(), MembershipEntitlement.VIP_AREA_ACCESS))

    async def test_inactive_membership_has_no_entitlements(self):
        cancelled = membership(status="cancelled")
        self.assertFalse(await self.check(cancelled, MembershipEntitlement.GYM_FLOOR_ACCESS))

    async def test_membership_unreachable_is_a_503(self):
        failing = AsyncMock(side_effect=httpx.ConnectError("membership is down"))
        with patch(f"{READERS}.get_membership", failing), self.assertRaises(AppError) as raised:
            await MembershipReader(MagicMock()).has_entitlement(
                uuid4(), MembershipEntitlement.GYM_FLOOR_ACCESS
            )
        self.assertEqual(raised.exception.status_code, HTTPStatus.SERVICE_UNAVAILABLE)


if __name__ == "__main__":
    unittest.main()
