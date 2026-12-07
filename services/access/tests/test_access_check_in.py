import unittest
from unittest.mock import AsyncMock, MagicMock

import tests  # noqa: F401  (sets test-only settings before app modules are imported)
from app.core.exceptions import AppError
from app.models.access import AccessEvent, AccessZone
from app.modules.access.access_service import AccessService


class CheckInAccountTests(unittest.IsolatedAsyncioTestCase):
    def make_service(self, active):
        """active: what identity's snapshot says about the account (False also covers a
        user identity does not know)."""
        session = MagicMock()
        session.commit = AsyncMock()
        session.flush = AsyncMock()
        session.rollback = AsyncMock()
        session.refresh = AsyncMock()
        policy = MagicMock()
        policy.check = AsyncMock(return_value=True)
        identity = MagicMock()
        identity.is_active = AsyncMock(return_value=active)
        service = AccessService(
            policies={AccessZone.VIP_SAUNA: policy},
            occupancy=MagicMock(),
            identity=identity,
        )
        return service, session, policy

    async def test_disabled_account_is_refused_before_a_place_is_taken(self):
        service, session, policy = self.make_service(False)

        with self.assertRaises(AppError):
            await service.check_in(session, 3, AccessZone.VIP_SAUNA, source="face_recognition")

        policy.check.assert_not_awaited()
        session.commit.assert_not_awaited()

    async def test_account_is_checked_with_identity_not_a_users_table(self):
        service, session, _ = self.make_service(True)

        await service.check_in(session, 3, AccessZone.VIP_SAUNA, source="face_recognition")

        service.identity.is_active.assert_awaited_once_with(3)

    async def test_active_account_goes_on_to_the_zone_rules(self):
        service, session, policy = self.make_service(True)

        await service.check_in(session, 3, AccessZone.VIP_SAUNA, source="face_recognition")

        policy.check.assert_awaited_once_with(session, 3, AccessZone.VIP_SAUNA)
        # The service now saves the access log itself (BaseService.save).
        session.commit.assert_awaited_once()


class ManualCheckInTests(unittest.IsolatedAsyncioTestCase):
    make_service = CheckInAccountTests.make_service

    async def test_manual_check_in_records_the_staff_member_and_reason(self):
        service, session, policy = self.make_service(True)

        await service.check_in(
            session,
            3,
            AccessZone.VIP_SAUNA,
            source="manual",
            event=AccessEvent.MANUAL_CHECK_IN,
            staff_id=7,
            reason="Scanner offline",
        )

        access_log = session.add.call_args.args[0]
        self.assertEqual(access_log.event, AccessEvent.MANUAL_CHECK_IN)
        self.assertEqual(access_log.performed_by_staff_id, 7)
        self.assertEqual(access_log.staff_reason, "Scanner offline")
        policy.check.assert_awaited_once_with(session, 3, AccessZone.VIP_SAUNA)

    async def test_manual_check_in_without_staff_or_reason_is_refused(self):
        service, session, policy = self.make_service(True)

        for staff_id, reason in ((None, "Scanner offline"), (7, None), (7, "")):
            with self.subTest(staff_id=staff_id, reason=reason):
                with self.assertRaises(AppError):
                    await service.check_in(
                        session,
                        3,
                        AccessZone.VIP_SAUNA,
                        source="manual",
                        event=AccessEvent.MANUAL_CHECK_IN,
                        staff_id=staff_id,
                        reason=reason,
                    )

        policy.check.assert_not_awaited()
        session.commit.assert_not_awaited()

    async def test_scanner_check_in_has_no_staff_details(self):
        service, session, _ = self.make_service(True)

        await service.check_in(session, 3, AccessZone.VIP_SAUNA, source="face_recognition")

        access_log = session.add.call_args.args[0]
        self.assertIsNone(access_log.performed_by_staff_id)
        self.assertIsNone(access_log.staff_reason)


if __name__ == "__main__":
    unittest.main()
