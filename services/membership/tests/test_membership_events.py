"""Membership's commits, Redis snapshots and events together (need Postgres and Redis)."""

import asyncio
from datetime import timedelta
from http import HTTPStatus
from unittest.mock import patch
from uuid import uuid4

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.redis import get_redis_client
from app.events import MembershipPublisher
from app.main import app
from app.models import (
    Base,
    Membership,
    MembershipEntitlement,
    MembershipStatus,
    StripeEvent,
)
from app.modules.memberships.payment_gateway import PaymentResult, PaymentStatus
from app.modules.memberships.service import MembershipService
from app.modules.payments.service import StripeWebhookService
from app.shared.constants import MEMBERSHIP_EVENT_STREAM
from shared.exceptions import AppError
from shared.helpers import utc_today
from shared.snapshots import membership_key, plan_key, read_snapshot
from shared.testing import DatabaseTestCase, RedisTestCase, internal_headers

INTERNAL = internal_headers()


class UniqueCheckoutGateway:
    """Returns a new pending Checkout reference for every purchase."""

    async def create_checkout(self, amount_minor, currency, *, plan_name):
        return PaymentResult(
            reference=f"cs_test_{uuid4().hex}",
            status=PaymentStatus.PENDING,
            amount_minor=amount_minor,
            currency=currency,
        )


class MembershipEventTests(DatabaseTestCase, RedisTestCase):
    metadata = Base.metadata

    async def asyncSetUp(self) -> None:
        await RedisTestCase.asyncSetUp(self)
        await DatabaseTestCase.asyncSetUp(self)
        self.publisher = MembershipPublisher(self.redis)
        async with self.sessions() as session:
            self.plan = await MembershipService(session).create_plan(
                name="Premium",
                price_minor=7000,
                currency="EUR",
                duration_days=30,
                booking_window_days=7,
                weekly_booking_limit=10,
                entitlements={
                    MembershipEntitlement.GYM_FLOOR_ACCESS,
                    MembershipEntitlement.VIP_AREA_ACCESS,
                },
            )

    async def asyncTearDown(self) -> None:
        app.dependency_overrides.clear()
        await DatabaseTestCase.asyncTearDown(self)
        await RedisTestCase.asyncTearDown(self)

    def memberships(self, session: AsyncSession) -> MembershipService:
        return MembershipService(session, UniqueCheckoutGateway(), self.publisher)

    def webhook(self, session: AsyncSession) -> StripeWebhookService:
        return StripeWebhookService(session, self.publisher)

    async def events(self) -> list[str]:
        return [fields["type"] for _, fields in await self.redis.xrange(MEMBERSHIP_EVENT_STREAM)]

    async def purchase(self, user_id):
        async with self.sessions() as session:
            return await self.memberships(session).purchase(user_id, self.plan.id)

    async def pay(self, checkout_id: str, event_id: str = "evt_1", paid: bool = True) -> str:
        async with self.sessions() as session:
            return await self.webhook(session).process_checkout(
                stripe_event_id=event_id,
                stripe_session_id=checkout_id,
                payment_succeeded=paid,
            )

    async def test_concurrent_purchases_for_one_member_create_one_pending_membership(self) -> None:
        user_id = uuid4()
        results = await asyncio.gather(
            self.purchase(user_id), self.purchase(user_id), return_exceptions=True
        )
        conflicts = [item for item in results if isinstance(item, AppError)]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0].status_code, HTTPStatus.CONFLICT)
        async with self.sessions() as session:
            count = await session.scalar(
                select(func.count(Membership.id)).where(Membership.user_id == user_id)
            )
        self.assertEqual(count, 1)

    async def test_paid_checkout_writes_snapshot_and_activation_event_together(self) -> None:
        user_id = uuid4()
        purchase = await self.purchase(user_id)
        self.assertEqual(await self.pay(purchase.payment.reference), "activated")

        snapshot = await read_snapshot(self.redis, membership_key(user_id))
        self.assertEqual(snapshot["status"], "active")
        self.assertEqual(snapshot["plan_id"], self.plan.id)
        plan = await read_snapshot(self.redis, plan_key(self.plan.id))
        self.assertIn("vip_area_access", plan["entitlements"])
        self.assertEqual(await self.events(), ["MembershipActivated"])

        self.assertEqual(await self.pay(purchase.payment.reference), "ignored")
        self.assertEqual(await self.events(), ["MembershipActivated"])

    async def test_paid_renewal_publishes_membership_renewed(self) -> None:
        user_id = uuid4()
        await self.pay((await self.purchase(user_id)).payment.reference, "evt_first")
        async with self.sessions() as session:
            renewal = await self.memberships(session).renew(user_id)
        await self.pay(renewal.payment.reference, "evt_renewal")
        self.assertEqual((await self.events())[-1], "MembershipRenewed")
        snapshot = await read_snapshot(self.redis, membership_key(user_id))
        self.assertEqual(snapshot["membership_id"], renewal.membership.id)

    async def test_failure_part_way_through_the_webhook_keeps_nothing(self) -> None:
        user_id = uuid4()
        purchase = await self.purchase(user_id)
        with patch.object(
            MembershipService, "member_state", side_effect=RuntimeError("crash mid-way")
        ):
            with self.assertRaises(RuntimeError):
                await self.pay(purchase.payment.reference)
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(select(func.count(StripeEvent.id))), 0)
            stored = await session.get(Membership, purchase.membership.id)
            self.assertEqual(stored.status, MembershipStatus.PENDING)
        self.assertIsNone(await read_snapshot(self.redis, membership_key(user_id)))
        self.assertEqual(await self.events(), [])
        # Stripe's retry is processed normally, not treated as a duplicate.
        self.assertEqual(await self.pay(purchase.payment.reference), "activated")

    async def test_failed_payment_publishes_payment_failed_only(self) -> None:
        purchase = await self.purchase(uuid4())
        self.assertEqual(await self.pay(purchase.payment.reference, paid=False), "cancelled")
        self.assertEqual(await self.events(), ["PaymentFailed"])

    async def test_cancel_updates_snapshot_and_publishes_event(self) -> None:
        user_id = uuid4()
        await self.pay((await self.purchase(user_id)).payment.reference)
        async with self.sessions() as session:
            await self.memberships(session).cancel(user_id)
        snapshot = await read_snapshot(self.redis, membership_key(user_id))
        self.assertEqual(snapshot["status"], "none")
        self.assertEqual((await self.events())[-1], "MembershipCancelled")

    async def test_plan_update_rewrites_the_plan_key_with_a_newer_version(self) -> None:
        async with self.sessions() as session:
            await self.memberships(session).update_plan(self.plan.id, weekly_booking_limit=12)
        self.assertEqual(await self.redis.hget(plan_key(self.plan.id), "version"), "2")
        plan = await read_snapshot(self.redis, plan_key(self.plan.id))
        self.assertEqual(plan["weekly_booking_limit"], 12)

    async def test_internal_endpoint_needs_token_and_refills_missing_keys(self) -> None:
        user_id = uuid4()
        async with self.sessions() as session:
            session.add(
                Membership(
                    user_id=user_id,
                    plan_id=self.plan.id,
                    status=MembershipStatus.ACTIVE,
                    starts_on=utc_today(),
                    ends_on=utc_today() + timedelta(days=29),
                )
            )
            await session.commit()

        async def test_session():
            async with self.sessions() as session:
                yield session

        app.dependency_overrides[get_db_session] = test_session
        app.dependency_overrides[get_redis_client] = lambda: self.redis
        url = f"/internal/members/{user_id}/membership"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://membership"
        ) as client:
            self.assertEqual((await client.get(url)).status_code, 401)
            body = (await client.get(url, headers=INTERNAL)).json()
        self.assertEqual(body["membership"]["status"], "active")
        self.assertEqual(body["plan"]["name"], "Premium")
        self.assertIsNotNone(await read_snapshot(self.redis, membership_key(user_id)))

    async def test_internal_paths_are_not_in_the_public_openapi(self) -> None:
        paths = app.openapi()["paths"]
        self.assertTrue(all(not path.startswith("/internal") for path in paths))
        self.assertIn("/api/v1/payments/stripe/webhook", paths)
