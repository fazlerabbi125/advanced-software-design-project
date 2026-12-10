"""Business logic for verified Stripe webhook events."""

import logging

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.events import MembershipPublisher, membership_event
from app.models.memberships import Membership, MembershipStatus, StripeEvent
from app.modules.memberships.service import MembershipService
from shared.base_service import BaseService
from shared.events import Event, EventType

logger = logging.getLogger(__name__)


class StripeWebhookService(BaseService):
    def __init__(
        self,
        session: AsyncSession,
        publisher: MembershipPublisher | None = None,
        memberships: MembershipService | None = None,
    ) -> None:
        super().__init__(session)
        self.publisher = publisher
        self.memberships = memberships or MembershipService(session)

    async def process_checkout(
        self,
        *,
        stripe_event_id: str,
        stripe_session_id: str,
        payment_succeeded: bool,
        commit: bool = True,
    ) -> str:
        """Apply one verified Checkout outcome to its pending membership.

        The steps depend on each other, so they form one unit of work that commits once at the
        end: record the Stripe event id, cancel the membership being renewed, then activate (or
        cancel) the pending one. If any step fails nothing is kept, so Stripe's retry is not
        mistaken for a duplicate. ``ON CONFLICT DO NOTHING`` makes concurrent retries harmless.
        """
        membership = await self.session.scalar(
            select(Membership)
            .where(Membership.stripe_session_id == stripe_session_id)
            .options(selectinload(Membership.plan))
            .with_for_update()
        )
        if membership is None:
            return "unknown_checkout"
        if membership.status != MembershipStatus.PENDING:
            if payment_succeeded:
                logger.warning(
                    "Ignored paid Stripe Checkout for non-pending membership: membership_id=%s",
                    membership.id,
                )
            return "ignored"

        inserted_event_id = await self.session.scalar(
            insert(StripeEvent)
            .values(stripe_event_id=stripe_event_id, membership_id=membership.id)
            .on_conflict_do_nothing(index_elements=[StripeEvent.stripe_event_id])
            .returning(StripeEvent.id)
        )
        if inserted_event_id is None:
            return "duplicate"

        if not payment_succeeded:
            membership.status = MembershipStatus.CANCELLED
            await self.save(commit=commit)
            if commit and self.publisher is not None:
                await self.publisher.event_only(
                    Event(
                        type=EventType.PAYMENT_FAILED,
                        data={"user_id": str(membership.user_id), "membership_id": membership.id},
                    )
                )
            return "cancelled"

        version = await self.memberships.lock_member(membership.user_id)
        renewed = membership.renewed_from_membership_id is not None
        if renewed:
            predecessor = await self.session.scalar(
                select(Membership)
                .where(
                    Membership.id == membership.renewed_from_membership_id,
                    Membership.user_id == membership.user_id,
                )
                .with_for_update()
            )
            if predecessor is not None and predecessor.status == MembershipStatus.ACTIVE:
                predecessor.status = MembershipStatus.CANCELLED
        membership.status = MembershipStatus.ACTIVE
        # Flush so the snapshot is read from the state this transaction will commit.
        await self.save(commit=False)
        state = await self.memberships.member_state(membership.user_id, version)
        await self.save(commit=commit)
        if commit and self.publisher is not None:
            event_type = EventType.MEMBERSHIP_RENEWED if renewed else EventType.MEMBERSHIP_ACTIVATED
            await self.publisher.member_changed(
                state,
                membership_event(event_type, membership, stripe_session_id=stripe_session_id),
            )
        return "activated"
