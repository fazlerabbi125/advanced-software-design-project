import unittest
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from shared.auth import Caller, UserRole, get_current_caller
from shared.testing import apply_test_environment


def booking_app(service, caller=None):
    """The bookings router with its dependencies replaced, so nothing connects.

    App modules are imported here, not at the top of the file: importing them reads the
    service settings, so the test-only values must be set first (real ones are kept).
    """
    apply_test_environment()
    from app.modules.bookings.dependencies import get_booking_service, get_event_publisher
    from app.modules.bookings.endpoints.v1 import router

    app = FastAPI()
    app.include_router(router)
    if caller is not None:
        # The signed-in member comes from the access token (shared.auth), not a users table.
        app.dependency_overrides[get_current_caller] = lambda: caller
    app.dependency_overrides[get_booking_service] = lambda: service
    app.dependency_overrides[get_event_publisher] = lambda: AsyncMock()
    return app


class BookingApiTests(unittest.TestCase):
    def test_all_failures_are_returned_as_422(self):
        from app.core.exceptions import AppError
        from app.modules.bookings.eligibility import EligibilityFailure

        service = AsyncMock()
        failures = [
            EligibilityFailure("plan_entitlement", "not included"),
            EligibilityFailure("weekly_limit", "limit reached"),
        ]
        service.create.side_effect = AppError("booking eligibility failed", 422, failures)
        app = booking_app(service, Caller(uuid4(), UserRole.MEMBER))
        with TestClient(app) as client:
            response = client.post("/bookings", json={"timetable_session_id": 1})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            response.json()["detail"],
            [
                {"code": "plan_entitlement", "message": "not included"},
                {"code": "weekly_limit", "message": "limit reached"},
            ],
        )

    def test_booking_needs_a_signed_in_member(self):
        with TestClient(booking_app(AsyncMock())) as client:
            response = client.post("/bookings", json={"timetable_session_id": 1})
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
