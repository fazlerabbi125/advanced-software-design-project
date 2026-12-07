import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

import tests  # noqa: F401  (sets test-only settings before app modules are imported)
from app.core.exceptions import AppError
from app.models.access import AccessEvent, AccessLog, AccessZone, DeniedAccessReason
from app.modules.access.access_service import CheckInResult
from app.modules.access.scanner_service import (
    AuthenticatedScanner,
    ScannerCheckInService,
)
from app.modules.access.schemas import DeviceCheckInRequest
from shared.testing import apply_test_environment


class ScannerCheckInServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.session = MagicMock()
        self.session.scalar = AsyncMock()
        self.session.commit = AsyncMock()
        self.session.flush = AsyncMock()
        self.session.rollback = AsyncMock()
        self.access = MagicMock()
        self.access.check_in = AsyncMock()
        # Identity's snapshot maps a biometric template to its member.
        self.identity = MagicMock()
        self.identity.user_for_template = AsyncMock(return_value=None)
        self.service = ScannerCheckInService(self.access, self.identity)
        self.scanner = AuthenticatedScanner(AccessZone.VIP_SAUNA, "a" * 64)
        self.template_id = uuid4()
        self.settings = SimpleNamespace(biometric_min_confidence=0.80)

    def payload(self, confidence: float = 0.92) -> DeviceCheckInRequest:
        return DeviceCheckInRequest(template_id=self.template_id, confidence=confidence)

    async def test_known_template_uses_direct_lookup_and_checks_only_its_member(self) -> None:
        user_id = uuid4()
        self.identity.user_for_template.return_value = user_id
        expected = MagicMock(spec=CheckInResult)
        self.access.check_in.return_value = expected

        with patch("app.modules.access.scanner_service.get_settings", return_value=self.settings):
            result = await self.service.check_in(self.session, self.payload(), self.scanner)

        self.assertIs(result, expected)
        self.identity.user_for_template.assert_awaited_once_with(self.template_id)
        self.session.scalar.assert_not_awaited()  # no member_profiles table in access
        self.access.check_in.assert_awaited_once_with(
            self.session, user_id, AccessZone.VIP_SAUNA, source="face_recognition", commit=True
        )
        self.session.add.assert_not_called()

    async def test_unknown_template_is_audited_without_enumerating_profiles(self) -> None:
        self.identity.user_for_template.return_value = None

        with patch("app.modules.access.scanner_service.get_settings", return_value=self.settings):
            with self.assertRaisesRegex(AppError, "unknown biometric template"):
                await self.service.check_in(self.session, self.payload(), self.scanner)

        self.identity.user_for_template.assert_awaited_once_with(self.template_id)
        self.access.check_in.assert_not_awaited()
        attempt = self.session.add.call_args.args[0]
        self.assertEqual(attempt.reason, DeniedAccessReason.UNKNOWN_TEMPLATE)
        self.assertEqual(attempt.biometric_template_id, self.template_id)
        # The refusal is saved by the service before the error is raised.
        self.session.commit.assert_awaited_once()

    async def test_low_confidence_is_audited_before_profile_lookup(self) -> None:
        with patch("app.modules.access.scanner_service.get_settings", return_value=self.settings):
            with self.assertRaisesRegex(AppError, "confidence is too low"):
                await self.service.check_in(self.session, self.payload(0.79), self.scanner)

        self.identity.user_for_template.assert_not_awaited()
        attempt = self.session.add.call_args.args[0]
        self.assertEqual(attempt.reason, DeniedAccessReason.LOW_CONFIDENCE)

    async def test_access_and_capacity_denials_are_audited(self) -> None:
        self.identity.user_for_template.return_value = uuid4()
        for error, expected_reason, expected_status in (
            (AppError("membership is inactive", 403), DeniedAccessReason.ACCESS_DENIED, 403),
            (AppError("zone is full", 409), DeniedAccessReason.ZONE_FULL, 409),
        ):
            with self.subTest(error=type(error).__name__):
                self.access.check_in.side_effect = error
                with patch(
                    "app.modules.access.scanner_service.get_settings", return_value=self.settings
                ):
                    with self.assertRaises(AppError) as raised:
                        await self.service.check_in(self.session, self.payload(), self.scanner)
                self.assertEqual(raised.exception.status_code, expected_status)
                self.assertEqual(self.session.add.call_args.args[0].reason, expected_reason)


class DeviceCheckInApiTests(unittest.TestCase):
    def setUp(self) -> None:
        # App modules read the service settings when imported: set test-only values first.
        apply_test_environment()
        from app.core.database import get_db_session
        from app.modules.access.dependencies import (
            get_authenticated_scanner,
            get_scanner_check_in_service,
        )
        from app.modules.access.endpoints.v1 import router

        self.session = MagicMock()
        self.session.commit = AsyncMock()
        self.session.rollback = AsyncMock()
        self.service = MagicMock()
        self.service.check_in = AsyncMock()
        self.template_id = uuid4()
        self.scanner = AuthenticatedScanner(AccessZone.VIP_SAUNA, "a" * 64)
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db_session] = lambda: self.session
        app.dependency_overrides[get_scanner_check_in_service] = lambda: self.service
        app.dependency_overrides[get_authenticated_scanner] = lambda: self.scanner
        self.client = TestClient(app)

    def request(self, confidence: float = 0.92):
        return self.client.post(
            "/access/device-check-in",
            headers={"X-Device-Key": "not-used-by-overridden-dependency"},
            json={"template_id": str(self.template_id), "confidence": confidence},
        )

    def test_device_endpoint_forwards_template_and_confidence(self) -> None:
        member_id = uuid4()
        self.service.check_in.return_value = CheckInResult(
            access_log=AccessLog(
                id=1,
                member_id=member_id,
                event=AccessEvent.CHECK_IN,
                zone=AccessZone.VIP_SAUNA.value,
                source="face_recognition",
                occurred_at=datetime(2026, 10, 28, tzinfo=UTC),
            ),
            took_new_place=True,
        )

        response = self.request()

        self.assertEqual(response.status_code, 201)
        session, payload, scanner = self.service.check_in.await_args.args
        self.assertIs(session, self.session)
        self.assertEqual(payload.template_id, self.template_id)
        self.assertEqual(payload.confidence, 0.92)
        self.assertIs(scanner, self.scanner)
        # The service commits; the endpoint no longer does.
        self.session.commit.assert_not_awaited()

    def test_denied_scan_returns_the_error_without_endpoint_transaction_work(self) -> None:
        self.service.check_in.side_effect = AppError("unknown biometric template", 403)

        response = self.request()

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "unknown biometric template")
        # ScannerCheckInService saved the audit record itself before raising.
        self.session.commit.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
