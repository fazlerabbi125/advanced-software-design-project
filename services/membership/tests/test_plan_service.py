"""Membership plans, purchases, renewals and the Stripe webhook against a throwaway Postgres
schema (BFS_TEST_DATABASE_URL).

Ported from Part 1. Members are plain UUIDs now: the users table lives in identity's own
database. The Part 1 test that booked sessions under a new plan moved out with BookingService;
booking's suite owns it now.
"""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from app.models import (
    Base,
    Membership,
    MembershipEntitlement,
    MembershipStatus,
    PlanEntitlement,
    StripeEvent,
)
from app.modules.memberships.payment_gateway import PaymentResult, PaymentStatus
from app.modules.memberships.service import MembershipService
from app.modules.payments.service import StripeWebhookService
from shared.exceptions import AppError
from shared.helpers import utc_today
from shared.pagination import PageParams
from shared.testing import DatabaseTestCase

CLASS = MembershipEntitlement.CLASS_BOOKING
POOL = MembershipEntitlement.POOL_BOOKING
GYM = MembershipEntitlement.GYM_FLOOR_ACCESS


class PendingPaymentGateway:
    def __init__(self, reference="checkout_test"):
        self.reference = reference

    async def create_checkout(self, amount_minor, currency, *, plan_name):
        return PaymentResult(
            reference=self.reference,
            status=PaymentStatus.PENDING,
            amount_minor=amount_minor,
            currency=currency,
        )


class PlanServiceTests(DatabaseTestCase):
    metadata = Base.metadata

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.standard = await self.create(
            "Standard", price_minor=4500, window=3, limit=5, entitlements={GYM, CLASS, POOL}
        )

    async def create(self, name, price_minor=2500, window=1, limit=1, entitlements=(CLASS,)):
        async with self.sessions() as session:
            return await MembershipService().create_plan(
                session,
                name=name,
                price_minor=price_minor,
                currency="EUR",
                duration_days=30,
                booking_window_days=window,
                weekly_booking_limit=limit,
                entitlements=set(entitlements),
            )

    async def add_membership(self, user_id, **fields):
        async with self.sessions() as session:
            membership = Membership(user_id=user_id, plan_id=self.standard.id, **fields)
            session.add(membership)
            await session.commit()
            return membership.id

    async def entitlements_of(self, plan_id):
        async with self.sessions() as session:
            rows = await session.scalars(
                select(PlanEntitlement.entitlement).where(PlanEntitlement.plan_id == plan_id)
            )
            return set(rows.all())

    async def test_created_plan_is_stored_and_on_sale(self):
        plan = await self.create("Student", window=2, limit=4, entitlements={GYM, CLASS})

        self.assertTrue(plan.is_active)
        self.assertEqual((plan.booking_window_days, plan.weekly_booking_limit), (2, 4))
        self.assertEqual(await self.entitlements_of(plan.id), {GYM, CLASS})
        async with self.sessions() as session:
            names = [
                item.name
                for item in (
                    await MembershipService().list_plans(session, PageParams(page=1, limit=20))
                ).items
            ]
        self.assertIn("Student", names)

    async def test_plan_names_are_unique_ignoring_case(self):
        with self.assertRaises(AppError):
            await self.create("standard")

    async def test_update_changes_only_given_fields_and_replaces_entitlements(self):
        async with self.sessions() as session:
            plan = await MembershipService().update_plan(
                session, self.standard.id, weekly_booking_limit=6, entitlements={GYM, POOL}
            )

        self.assertEqual(plan.weekly_booking_limit, 6)
        self.assertEqual(plan.booking_window_days, 3)
        self.assertEqual(plan.price_minor, 4500)
        self.assertEqual(await self.entitlements_of(plan.id), {GYM, POOL})

    async def test_every_plan_change_raises_its_version(self):
        self.assertEqual(self.standard.version, 1)
        async with self.sessions() as session:
            plan = await MembershipService().update_plan(
                session, self.standard.id, entitlements={GYM}
            )
        # Only entitlement rows changed, but the plan row is updated too.
        self.assertEqual(plan.version, 2)

    async def test_rename_checks_other_plans_but_allows_a_case_change(self):
        await self.create("Student")
        async with self.sessions() as session:
            service = MembershipService()
            with self.assertRaises(AppError):
                await service.update_plan(session, self.standard.id, name="STUDENT")
            plan = await service.update_plan(session, self.standard.id, name="STANDARD")
        self.assertEqual(plan.name, "STANDARD")

    async def test_unknown_plan_and_unknown_fields_are_refused(self):
        async with self.sessions() as session:
            service = MembershipService()
            with self.assertRaises(AppError):
                await service.update_plan(session, 99999, weekly_booking_limit=1)
            with self.assertRaises(AppError):
                await service.update_plan(session, self.standard.id, id=5)
            with self.assertRaises(AppError):
                await service.deactivate_plan(session, 99999)

    async def test_deactivated_plan_is_off_sale_but_listed_for_managers(self):
        async with self.sessions() as session:
            service = MembershipService()
            await service.deactivate_plan(session, self.standard.id)
            on_sale = [
                plan.id
                for plan in (await service.list_plans(session, PageParams(page=1, limit=20))).items
            ]
            everything = {
                plan.id: plan.is_active
                for plan in (
                    await service.list_all_plans(session, PageParams(page=1, limit=20))
                ).items
            }
        self.assertNotIn(self.standard.id, on_sale)
        self.assertEqual(everything[self.standard.id], False)

    async def test_cancellation_revokes_overlapping_active_renewals(self):
        today = utc_today()
        user_id = uuid4()
        await self.add_membership(
            user_id,
            status=MembershipStatus.ACTIVE,
            starts_on=today - timedelta(days=10),
            ends_on=today + timedelta(days=20),
        )
        renewed_id = await self.add_membership(
            user_id,
            status=MembershipStatus.ACTIVE,
            starts_on=today - timedelta(days=10),
            ends_on=today + timedelta(days=50),
        )

        async with self.sessions() as session:
            cancelled = await MembershipService().cancel(session, user_id)

        self.assertEqual(cancelled.id, renewed_id)
        async with self.sessions() as session:
            rows = list(
                (
                    await session.scalars(
                        select(Membership)
                        .where(Membership.user_id == user_id)
                        .order_by(Membership.id)
                    )
                ).all()
            )
            service = MembershipService()
            self.assertEqual([row.status for row in rows], [MembershipStatus.CANCELLED] * 2)
            self.assertFalse(await service.has_active_membership(session, user_id, today))
            self.assertFalse(await service.has_entitlement(session, user_id, GYM, today))

            purchased = await MembershipService(PendingPaymentGateway()).purchase(
                session, user_id, self.standard.id
            )
            self.assertEqual(purchased.membership.status, MembershipStatus.PENDING)

    async def test_paid_early_renewal_supersedes_predecessor_and_is_idempotent(self):
        today = utc_today()
        user_id = uuid4()
        predecessor_id = await self.add_membership(
            user_id,
            status=MembershipStatus.ACTIVE,
            starts_on=today - timedelta(days=10),
            ends_on=today + timedelta(days=20),
        )

        async with self.sessions() as session:
            renewal = await MembershipService(PendingPaymentGateway("checkout-success")).renew(
                session, user_id
            )
            renewal_id = renewal.membership.id
            self.assertEqual(renewal.membership.renewed_from_membership_id, predecessor_id)

        async with self.sessions() as session:
            outcome = await StripeWebhookService().process_checkout(
                session,
                stripe_event_id="event-success",
                stripe_session_id="checkout-success",
                payment_succeeded=True,
            )
        self.assertEqual(outcome, "activated")

        async with self.sessions() as session:
            predecessor = await session.get(Membership, predecessor_id)
            renewal = await session.get(Membership, renewal_id)
            self.assertEqual(predecessor.status, MembershipStatus.CANCELLED)
            self.assertEqual(renewal.status, MembershipStatus.ACTIVE)
            duplicate = await StripeWebhookService().process_checkout(
                session,
                stripe_event_id="event-success",
                stripe_session_id="checkout-success",
                payment_succeeded=True,
            )
            self.assertEqual(duplicate, "ignored")
            self.assertEqual(len((await session.scalars(select(StripeEvent))).all()), 1)

    async def test_failed_early_renewal_keeps_predecessor_active(self):
        today = utc_today()
        user_id = uuid4()
        predecessor_id = await self.add_membership(
            user_id,
            status=MembershipStatus.ACTIVE,
            starts_on=today - timedelta(days=10),
            ends_on=today + timedelta(days=20),
        )

        async with self.sessions() as session:
            renewal = await MembershipService(PendingPaymentGateway("checkout-failure")).renew(
                session, user_id
            )
            renewal_id = renewal.membership.id

        async with self.sessions() as session:
            outcome = await StripeWebhookService().process_checkout(
                session,
                stripe_event_id="event-failure",
                stripe_session_id="checkout-failure",
                payment_succeeded=False,
            )
        self.assertEqual(outcome, "cancelled")

        async with self.sessions() as session:
            predecessor = await session.get(Membership, predecessor_id)
            renewal = await session.get(Membership, renewal_id)
            self.assertEqual(predecessor.status, MembershipStatus.ACTIVE)
            self.assertEqual(renewal.status, MembershipStatus.CANCELLED)

    async def test_expired_renewal_has_no_predecessor_link(self):
        today = utc_today()
        user_id = uuid4()
        await self.add_membership(
            user_id,
            status=MembershipStatus.EXPIRED,
            starts_on=today - timedelta(days=40),
            ends_on=today - timedelta(days=10),
        )

        async with self.sessions() as session:
            renewal = await MembershipService(PendingPaymentGateway("checkout-expired")).renew(
                session, user_id
            )

        self.assertIsNone(renewal.membership.renewed_from_membership_id)
