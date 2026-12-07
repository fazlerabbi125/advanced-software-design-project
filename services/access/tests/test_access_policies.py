"""Zone rules use the member's membership snapshot and the Redis occupancy count."""

import unittest
from http import HTTPStatus
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import tests  # noqa: F401  (sets test-only settings before app modules are imported)
from app.core.exceptions import AppError
from app.models.access import AccessZone
from app.modules.access.occupancy import Entry, EntryOutcome
from app.modules.access.policies import GymFloorPolicy, VipAreaPolicy
from app.modules.access.readers import MembershipEntitlement


def readers(has_entitlement):
    memberships = MagicMock()
    memberships.has_entitlement = AsyncMock(return_value=has_entitlement)
    occupancy = MagicMock()
    occupancy.enter = AsyncMock(return_value=Entry(EntryOutcome.ADMITTED))
    return memberships, occupancy


class GymFloorPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_member_with_gym_floor_access_is_admitted(self):
        memberships, occupancy = readers(True)
        member_id = uuid4()

        took_place = await GymFloorPolicy(memberships, occupancy).check(
            MagicMock(), member_id, AccessZone.GYM_FLOOR
        )

        self.assertTrue(took_place)
        memberships.has_entitlement.assert_awaited_once_with(
            member_id, MembershipEntitlement.GYM_FLOOR_ACCESS
        )

    async def test_member_without_it_is_refused_and_not_counted(self):
        memberships, occupancy = readers(False)

        with self.assertRaises(AppError) as raised:
            await GymFloorPolicy(memberships, occupancy).check(
                MagicMock(), uuid4(), AccessZone.GYM_FLOOR
            )

        self.assertEqual(raised.exception.status_code, HTTPStatus.FORBIDDEN)
        occupancy.enter.assert_not_awaited()


class VipAreaPolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_vip_rooms_need_vip_area_access(self):
        memberships, occupancy = readers(False)

        with self.assertRaises(AppError):
            await VipAreaPolicy(memberships, occupancy, capacity=8).check(
                MagicMock(), uuid4(), AccessZone.VIP_SAUNA
            )

        self.assertEqual(
            memberships.has_entitlement.await_args.args[1], MembershipEntitlement.VIP_AREA_ACCESS
        )
        occupancy.enter.assert_not_awaited()

    async def test_full_room_puts_the_member_on_the_waiting_list(self):
        memberships, occupancy = readers(True)
        occupancy.enter.return_value = Entry(EntryOutcome.WAITLISTED, waitlist_position=2)

        with self.assertRaisesRegex(AppError, "number 2 on the waiting list") as raised:
            await VipAreaPolicy(memberships, occupancy, capacity=8).check(
                MagicMock(), uuid4(), AccessZone.VIP_SAUNA
            )

        self.assertEqual(raised.exception.status_code, HTTPStatus.CONFLICT)


if __name__ == "__main__":
    unittest.main()
