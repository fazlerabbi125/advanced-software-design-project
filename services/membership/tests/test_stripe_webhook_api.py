"""The Stripe webhook endpoint with real signed payloads (the service itself is faked).

Part 1 only tested the service behind the webhook, so a payload-parsing bug in the endpoint
(Stripe SDK objects stopped supporting .get()) went unnoticed until the Docker smoke test.
"""

import hashlib
import hmac
import json
import time
import unittest
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.modules.payments.dependencies import get_stripe_webhook_service
from app.modules.payments.endpoints.v1 import router


def event(event_type: str, **checkout: object) -> dict:
    return {
        "id": "evt_test_1",
        "object": "event",
        "type": event_type,
        "data": {"object": {"id": "cs_test_1", "object": "checkout.session", **checkout}},
    }


class StripeWebhookEndpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = AsyncMock()
        self.service.process_checkout.return_value = "activated"
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_stripe_webhook_service] = lambda: self.service
        app.dependency_overrides[_session_dependency()] = lambda: object()
        self.client = TestClient(app)
        self.secret = get_settings().stripe_webhook_secret.get_secret_value()

    def post(self, payload: dict, signature: str | None = None):
        body = json.dumps(payload).encode()
        if signature is None:
            timestamp = str(int(time.time()))
            digest = hmac.new(
                self.secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
            ).hexdigest()
            signature = f"t={timestamp},v1={digest}"
        return self.client.post(
            "/payments/stripe/webhook",
            content=body,
            headers={"Stripe-Signature": signature, "Content-Type": "application/json"},
        )

    def test_paid_checkout_is_processed(self) -> None:
        response = self.post(event("checkout.session.completed", payment_status="paid"))
        self.assertEqual(response.json(), {"status": "activated"})
        kwargs = self.service.process_checkout.await_args.kwargs
        self.assertEqual(kwargs["stripe_session_id"], "cs_test_1")
        self.assertTrue(kwargs["payment_succeeded"])

    def test_unpaid_or_unknown_events_are_ignored(self) -> None:
        unpaid = self.post(event("checkout.session.completed", payment_status="unpaid"))
        missing = self.post(event("checkout.session.completed"))
        other = self.post(event("invoice.paid"))
        for response in (unpaid, missing, other):
            self.assertEqual(response.json(), {"status": "ignored"})
        self.service.process_checkout.assert_not_awaited()

    def test_expired_checkout_cancels(self) -> None:
        self.service.process_checkout.return_value = "cancelled"
        response = self.post(event("checkout.session.expired"))
        self.assertEqual(response.json(), {"status": "cancelled"})
        self.assertFalse(self.service.process_checkout.await_args.kwargs["payment_succeeded"])

    def test_bad_signature_is_rejected(self) -> None:
        response = self.post(event("checkout.session.completed"), signature="t=1,v1=bad")
        self.assertEqual(response.status_code, 400)


def _session_dependency():
    from app.core.database import get_db_session

    return get_db_session
