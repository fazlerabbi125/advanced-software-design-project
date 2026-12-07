"""Equipment endpoints with the service replaced by a mock (no database or Redis)."""

import os
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import ANY, AsyncMock
from uuid import uuid4

import jwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.models.facilities import EquipmentFault, EquipmentUnit, FaultStatus
from app.modules.facilities.dependencies import get_facilities_service
from app.modules.facilities.endpoints.v1 import router
from shared.auth import Caller, UserRole, get_current_caller
from shared.exceptions import AppError
from shared.pagination import PageMeta, PageResult

NOW = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)
MEMBER_ID, STAFF_ID = uuid4(), uuid4()


def unit(**fields):
    values = {
        "id": 2,
        "name": "Squat Rack 2",
        "equipment_type": "squat_rack",
        "zone": "gym_floor",
        "in_service": True,
    }
    return EquipmentUnit(**(values | fields))


def fault(**fields):
    values = {
        "id": 7,
        "unit_id": 2,
        "reported_by_id": MEMBER_ID,
        "description": "The safety catch is bent",
        "status": FaultStatus.REPORTED,
        "created_at": NOW,
        "reviewed_by_id": None,
        "reviewed_at": None,
        "resolved_by_id": None,
        "resolved_at": None,
    }
    return EquipmentFault(**(values | fields))


class EquipmentApiTests(unittest.TestCase):
    def setUp(self):
        self.service = AsyncMock()
        self.current_user = Caller(STAFF_ID, UserRole.STAFF)
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_current_caller] = lambda: self.current_user
        app.dependency_overrides[get_facilities_service] = lambda: self.service
        self.client = TestClient(app)

    def test_members_report_faults_but_cannot_manage_them(self):
        self.current_user = Caller(MEMBER_ID, UserRole.MEMBER)
        self.service.report_fault.return_value = fault()
        self.service.list_units.return_value = PageResult(
            [unit()], PageMeta(page=1, limit=20, total_pages=1, total_count=1)
        )

        report = self.client.post(
            "/equipment/2/faults", json={"description": "  The safety catch is bent "}
        )
        self.assertEqual(report.status_code, 201)
        self.service.report_fault.assert_awaited_once_with(
            ANY, 2, MEMBER_ID, "The safety catch is bent"
        )
        self.assertEqual(self.client.get("/equipment").json()["items"][0]["name"], "Squat Rack 2")

        staff_only = (
            self.client.post("/equipment", json={"name": "Rack 9", "equipment_type": "squat rack"}),
            self.client.get("/equipment/faults"),
            self.client.post("/equipment/faults/7/confirm"),
            self.client.post("/equipment/faults/7/dismiss"),
            self.client.post("/equipment/faults/7/resolve"),
        )
        self.assertEqual([item.status_code for item in staff_only], [403] * 5)

    def test_staff_filter_faults_by_status(self):
        self.service.list_faults.return_value = PageResult(
            [fault()], PageMeta(page=1, limit=20, total_pages=1, total_count=1)
        )
        response = self.client.get("/equipment/faults?status=reported")
        self.assertEqual(response.status_code, 200)
        self.service.list_faults.assert_awaited_once_with(ANY, ANY, FaultStatus.REPORTED)
        self.assertEqual(self.client.get("/equipment/faults?status=broken").status_code, 422)

    def test_report_validation_and_unknown_unit(self):
        for body in ({"description": "no"}, {"description": "x" * 1001}, {}):
            with self.subTest(body=body):
                self.assertEqual(
                    self.client.post("/equipment/2/faults", json=body).status_code, 422
                )
        self.service.report_fault.side_effect = AppError("missing", 404)
        response = self.client.post("/equipment/99/faults", json={"description": "Broken"})
        self.assertEqual(response.status_code, 404)

    def test_confirm_returns_only_the_fault(self):
        # Moving or cancelling the unit's slots is booking's job now (FaultConfirmed event),
        # so the response no longer lists moved slots or cancelled bookings.
        confirmed = fault(status=FaultStatus.CONFIRMED, reviewed_by_id=STAFF_ID, reviewed_at=NOW)
        self.service.confirm_fault.return_value = (confirmed, unit(in_service=False))
        response = self.client.post("/equipment/faults/7/confirm")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "confirmed")
        self.assertNotIn("moved_slots", response.json())
        self.service.confirm_fault.assert_awaited_once_with(ANY, 7, STAFF_ID, ANY)

    def test_fault_errors(self):
        for method, path in (
            ("confirm_fault", "confirm"),
            ("dismiss_fault", "dismiss"),
            ("resolve_fault", "resolve"),
        ):
            with self.subTest(path=path):
                getattr(self.service, method).side_effect = AppError("missing", 404)
                self.assertEqual(self.client.post(f"/equipment/faults/7/{path}").status_code, 404)
                getattr(self.service, method).side_effect = AppError("wrong state", 409)
                self.assertEqual(self.client.post(f"/equipment/faults/7/{path}").status_code, 409)

    def test_register_unit(self):
        self.service.register_unit.return_value = unit()
        response = self.client.post(
            "/equipment", json={"name": " Squat Rack 2 ", "equipment_type": "Squat rack"}
        )
        self.assertEqual(response.status_code, 201)
        self.service.register_unit.assert_awaited_once_with(
            ANY, "Squat Rack 2", "Squat rack", "gym_floor"
        )
        self.service.register_unit.side_effect = AppError("taken", 409)
        response = self.client.post(
            "/equipment", json={"name": "Squat Rack 2", "equipment_type": "squat rack"}
        )
        self.assertEqual(response.status_code, 409)


class TokenTests(unittest.TestCase):
    """Equipment checks identity's access token itself, with the shared secret."""

    def setUp(self):
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_facilities_service] = AsyncMock
        self.client = TestClient(app)

    def token(self, secret=None, **changes):
        claims = {
            "sub": str(STAFF_ID),
            "role": "member",
            "type": "access",
            "iss": os.environ["JWT_ISSUER"],
            "aud": os.environ["JWT_AUDIENCE"],
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        } | changes
        secret = secret or os.environ["JWT_ACCESS_SECRET_KEY"]
        return {"Authorization": f"Bearer {jwt.encode(claims, secret, algorithm='HS256')}"}

    def status(self, headers=None):
        return self.client.get("/equipment/faults", headers=headers).status_code

    def test_tokens(self):
        self.assertEqual(self.status(), 401)
        self.assertEqual(self.status(self.token(secret="wrong-secret-0123456789abcdef0123")), 401)
        self.assertEqual(self.status(self.token(type="refresh")), 401)
        self.assertEqual(self.status(self.token(aud="someone-else")), 401)
        self.assertEqual(self.status(self.token(role="nobody")), 401)
        self.assertEqual(self.status(self.token()), 403)  # valid, but members are not staff
        self.assertNotEqual(self.status(self.token(role="staff")), 401)


if __name__ == "__main__":
    unittest.main()
