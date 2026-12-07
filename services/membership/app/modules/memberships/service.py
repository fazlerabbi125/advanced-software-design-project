from dataclasses import dataclass
from datetime import date, timedelta
from http import HTTPStatus
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.events import (
    MembershipPublisher,
    MemberState,
    membership_event,
    membership_snapshot,
    plan_snapshot,
)
from app.models.memberships import (
    Membership,
    MembershipEntitlement,
    MembershipPlan,
    MembershipStatus,
    MemberVersion,
    PlanEntitlement,
)
from app.modules.memberships.payment_gateway import PaymentGateway, PaymentResult, PaymentStatus
from app.modules.memberships.states import state_of
from shared.base_service import BaseService
from shared.events import Event, EventType
from shared.exceptions import AppError
from shared.helpers import utc_now, utc_today
from shared.pagination import (
    CursorDirection,
    CursorMeta,
    CursorParams,
    CursorResult,
    PageMeta,
    PageParams,
    PageResult,
    encode_cursor,
)

# Plan columns a manager may set. Entitlements are handled separately because they are rows.
EDITABLE_PLAN_FIELDS = frozenset(
    {
        "name",
        "price_minor",
        "currency",
        "duration_days",
        "booking_window_days",
        "weekly_booking_limit",
        "is_active",
    }
)


@dataclass(frozen=True, slots=True)
class PurchaseResult:
    membership: Membership
    plan: MembershipPlan
    payment: PaymentResult


class MembershipService(BaseService):
    def __init__(
        self,
        payment_gateway: PaymentGateway | None = None,
        publisher: MembershipPublisher | None = None,
    ) -> None:
        self.payment_gateway = payment_gateway
        self.publisher = publisher

    async def list_for_user(
        self, session: AsyncSession, user_id: UUID, params: CursorParams
    ) -> CursorResult[Membership]:
        statement = select(Membership).where(Membership.user_id == user_id)
        if params.values:
            if len(params.values) != 2 or not isinstance(params.values[0], str):
                raise AppError("cursor is invalid", HTTPStatus.UNPROCESSABLE_ENTITY)
            try:
                ends_on = date.fromisoformat(params.values[0])
                membership_id = int(params.values[1])
            except (TypeError, ValueError) as error:
                raise AppError("cursor is invalid", HTTPStatus.UNPROCESSABLE_ENTITY) from error
            if params.direction == CursorDirection.NEXT:
                statement = statement.where(
                    (Membership.ends_on < ends_on)
                    | ((Membership.ends_on == ends_on) & (Membership.id < membership_id))
                ).order_by(Membership.ends_on.desc(), Membership.id.desc())
            else:
                statement = statement.where(
                    (Membership.ends_on > ends_on)
                    | ((Membership.ends_on == ends_on) & (Membership.id > membership_id))
                ).order_by(Membership.ends_on, Membership.id)
        elif params.direction == CursorDirection.PREVIOUS:
            raise AppError(
                "cursor is required for previous navigation", HTTPStatus.UNPROCESSABLE_ENTITY
            )
        else:
            statement = statement.order_by(Membership.ends_on.desc(), Membership.id.desc())
        rows = list((await session.scalars(statement.limit(params.limit + 1))).all())
        has_more = len(rows) > params.limit
        items = rows[: params.limit]
        if params.direction == CursorDirection.PREVIOUS:
            items.reverse()
        has_next = (
            has_more if params.direction == CursorDirection.NEXT else params.cursor is not None
        )
        has_previous = (
            params.cursor is not None if params.direction == CursorDirection.NEXT else has_more
        )
        return CursorResult(
            items=items,
            meta=CursorMeta(
                limit=params.limit,
                next_cursor=(
                    encode_cursor(items[-1].ends_on.isoformat(), items[-1].id)
                    if has_next and items
                    else None
                ),
                previous_cursor=(
                    encode_cursor(items[0].ends_on.isoformat(), items[0].id)
                    if has_previous and items
                    else None
                ),
                has_next=has_next,
                has_previous=has_previous,
            ),
        )

    async def list_plans(
        self, session: AsyncSession, params: PageParams
    ) -> PageResult[MembershipPlan]:
        filters = (MembershipPlan.is_active.is_(True), MembershipPlan.price_minor > 0)
        total_count = (
            await session.scalar(select(func.count(MembershipPlan.id)).where(*filters)) or 0
        )
        statement = (
            select(MembershipPlan)
            .where(*filters)
            .options(selectinload(MembershipPlan.entitlements))
            .order_by(MembershipPlan.price_minor, MembershipPlan.id)
            .offset(params.offset)
            .limit(params.limit)
        )
        return PageResult(
            items=list((await session.scalars(statement)).all()),
            meta=PageMeta(
                page=params.page,
                limit=params.limit,
                total_pages=(total_count + params.limit - 1) // params.limit,
                total_count=total_count,
            ),
        )

    async def list_all_plans(
        self, session: AsyncSession, params: PageParams
    ) -> PageResult[MembershipPlan]:
        """Every plan, including deactivated ones, for managers."""
        total_count = await session.scalar(select(func.count(MembershipPlan.id))) or 0
        statement = (
            select(MembershipPlan)
            .options(selectinload(MembershipPlan.entitlements))
            .order_by(
                MembershipPlan.is_active.desc(), MembershipPlan.price_minor, MembershipPlan.id
            )
            .offset(params.offset)
            .limit(params.limit)
        )
        return PageResult(
            items=list((await session.scalars(statement)).all()),
            meta=PageMeta(
                page=params.page,
                limit=params.limit,
                total_pages=(total_count + params.limit - 1) // params.limit,
                total_count=total_count,
            ),
        )

    async def get_plan(self, session: AsyncSession, plan_id: int) -> MembershipPlan:
        plan = await session.scalar(
            select(MembershipPlan)
            .where(MembershipPlan.id == plan_id)
            .options(selectinload(MembershipPlan.entitlements))
        )
        if plan is None:
            raise AppError("membership plan was not found", HTTPStatus.NOT_FOUND)
        return plan

    async def create_plan(
        self,
        session: AsyncSession,
        *,
        name: str,
        price_minor: int,
        currency: str,
        duration_days: int,
        booking_window_days: int,
        weekly_booking_limit: int,
        entitlements: set[MembershipEntitlement],
        commit: bool = True,
    ) -> MembershipPlan:
        """Add a plan as data. Booking and access rules read its limits and entitlements,
        so a new plan needs no code change."""
        await self.ensure_plan_name_free(session, name)
        plan = MembershipPlan(
            name=name,
            is_active=True,
            price_minor=price_minor,
            currency=currency,
            duration_days=duration_days,
            booking_window_days=booking_window_days,
            weekly_booking_limit=weekly_booking_limit,
            entitlements=[PlanEntitlement(entitlement=item) for item in sorted(entitlements)],
        )
        session.add(plan)
        await self._save_plan(session, commit=commit)
        plan = await self.get_plan(session, plan.id)
        if commit:
            await self._plan_changed(plan)
        return plan

    async def update_plan(
        self,
        session: AsyncSession,
        plan_id: int,
        *,
        entitlements: set[MembershipEntitlement] | None = None,
        commit: bool = True,
        **changes: object,
    ) -> MembershipPlan:
        """Change the given plan fields. Existing memberships keep their dates; new limits
        and entitlements apply to their next booking or check-in."""
        unknown = changes.keys() - EDITABLE_PLAN_FIELDS
        if unknown:
            raise AppError(
                f"cannot change plan fields: {', '.join(sorted(unknown))}",
                HTTPStatus.UNPROCESSABLE_ENTITY,
            )
        plan = await self.get_plan(session, plan_id)
        new_name = changes.get("name")
        if isinstance(new_name, str) and new_name.lower() != plan.name.lower():
            await self.ensure_plan_name_free(session, new_name, ignore_plan_id=plan.id)
        for field, value in changes.items():
            setattr(plan, field, value)
        if entitlements is not None:
            # Remove and add only the differences, so unchanged rows are never deleted and
            # re-inserted against the (plan, entitlement) unique constraint.
            current = {entry.entitlement: entry for entry in plan.entitlements}
            for entitlement, entry in current.items():
                if entitlement not in entitlements:
                    plan.entitlements.remove(entry)
            for entitlement in sorted(entitlements - current.keys()):
                plan.entitlements.append(PlanEntitlement(entitlement=entitlement))
        # Always update the plan row, so its version rises even when only entitlements change.
        plan.updated_at = utc_now()
        await self._save_plan(session, commit=commit)
        plan = await self.get_plan(session, plan.id)
        if commit:
            await self._plan_changed(plan)
        return plan

    async def deactivate_plan(
        self, session: AsyncSession, plan_id: int, *, commit: bool = True
    ) -> None:
        """Take a plan off sale. Current members keep it until it ends; it cannot be renewed."""
        plan = await self.get_plan(session, plan_id)
        plan.is_active = False
        await self.save(session, commit=commit)
        if commit:
            await self._plan_changed(plan)

    async def _plan_changed(self, plan: MembershipPlan) -> None:
        if self.publisher is not None:
            await self.publisher.plan_changed(
                plan, Event(type=EventType.PLAN_CHANGED, data=plan_snapshot(plan))
            )

    async def ensure_plan_name_free(
        self, session: AsyncSession, name: str, ignore_plan_id: int | None = None
    ) -> None:
        statement = select(MembershipPlan.id).where(func.lower(MembershipPlan.name) == name.lower())
        if ignore_plan_id is not None:
            statement = statement.where(MembershipPlan.id != ignore_plan_id)
        if await session.scalar(statement) is not None:
            raise AppError("a plan with this name already exists", HTTPStatus.CONFLICT)

    async def _save_plan(self, session: AsyncSession, *, commit: bool) -> None:
        try:
            await self.save(session, commit=commit)
        except IntegrityError as error:
            # The case-insensitive unique index closes the race with ensure_plan_name_free.
            raise AppError("a plan with this name already exists", HTTPStatus.CONFLICT) from error

    async def purchase(
        self, session: AsyncSession, user_id: UUID, plan_id: int, *, commit: bool = True
    ) -> PurchaseResult:
        if self.payment_gateway is None:
            raise AppError("payment gateway is not configured", HTTPStatus.INTERNAL_SERVER_ERROR)

        # A plan without a price is not on sale, so it is treated as not found.
        plan = await session.scalar(
            select(MembershipPlan).where(
                MembershipPlan.id == plan_id,
                MembershipPlan.is_active.is_(True),
                MembershipPlan.price_minor > 0,
            )
        )
        if plan is None:
            raise AppError("membership plan was not found", HTTPStatus.NOT_FOUND)

        # Lock this member until the transaction ends, so two purchases for the same member
        # run one after the other and the second sees the first membership.
        await self.lock_member(session, user_id)
        today = utc_today()
        if await self.has_pending_membership(session, user_id):
            raise AppError("you already have a payment awaiting completion", HTTPStatus.CONFLICT)
        if await self.has_active_membership(session, user_id, today):
            raise AppError("you already have an active membership", HTTPStatus.CONFLICT)

        payment = await self.payment_gateway.create_checkout(
            plan.price_minor, plan.currency, plan_name=plan.name
        )
        if payment.status == PaymentStatus.DECLINED:
            raise AppError("payment was declined", HTTPStatus.PAYMENT_REQUIRED)
        if payment.status != PaymentStatus.PENDING:
            raise AppError("payment could not be started", HTTPStatus.PAYMENT_REQUIRED)

        membership = Membership(
            user_id=user_id,
            plan_id=plan.id,
            status=MembershipStatus.PENDING,
            starts_on=today,
            # ends_on is inclusive, so a 30-day plan bought today ends on day 30.
            ends_on=today + timedelta(days=plan.duration_days - 1),
            payment_reference=payment.reference,
            stripe_session_id=payment.reference,
        )
        session.add(membership)
        await self.save(session, commit=commit)
        return PurchaseResult(membership=membership, plan=plan, payment=payment)

    async def latest_membership(
        self, session: AsyncSession, user_id: UUID, statuses: tuple[MembershipStatus, ...]
    ) -> Membership | None:
        statement = (
            select(Membership)
            .where(Membership.user_id == user_id, Membership.status.in_(statuses))
            .options(selectinload(Membership.plan))
            .order_by(Membership.id.desc())
            .limit(1)
        )
        return await session.scalar(statement)

    async def cancel(
        self, session: AsyncSession, user_id: UUID, *, commit: bool = True
    ) -> Membership:
        """Cancel every currently active membership for the member."""
        version = await self.lock_member(session, user_id)
        today = utc_today()
        memberships = list(
            (
                await session.scalars(
                    select(Membership)
                    .where(
                        Membership.user_id == user_id,
                        Membership.status == MembershipStatus.ACTIVE,
                        Membership.starts_on <= today,
                        Membership.ends_on >= today,
                    )
                    .options(selectinload(Membership.plan))
                    .order_by(Membership.id.desc())
                    .with_for_update()
                )
            ).all()
        )
        if not memberships:
            raise AppError("you do not have an active membership", HTTPStatus.NOT_FOUND)
        for membership in memberships:
            state_of(membership, today).cancel(membership)
        membership = memberships[0]
        # Flush first so the snapshot is read from the state this transaction will commit.
        await self.save(session, commit=False)
        state = await self.member_state(session, user_id, version)
        await self.save(session, commit=commit)
        if commit and self.publisher is not None:
            await self.publisher.member_changed(
                state, membership_event(EventType.MEMBERSHIP_CANCELLED, membership)
            )
        return membership

    async def renew(
        self, session: AsyncSession, user_id: UUID, *, commit: bool = True
    ) -> PurchaseResult:
        """Renew the member's latest membership on the same plan.

        What a renewal does depends on the membership's state (see states.py).
        The new dates are worked out first and only applied once payment succeeds.
        """
        if self.payment_gateway is None:
            raise AppError("payment gateway is not configured", HTTPStatus.INTERNAL_SERVER_ERROR)

        await self.lock_member(session, user_id)
        today = utc_today()
        if await self.has_pending_membership(session, user_id):
            raise AppError("you already have a payment awaiting completion", HTTPStatus.CONFLICT)
        membership = await self.latest_membership(
            session, user_id, (MembershipStatus.ACTIVE, MembershipStatus.EXPIRED)
        )
        if membership is None:
            raise AppError("you do not have a membership to renew", HTTPStatus.NOT_FOUND)
        plan = membership.plan
        if not plan.is_active or plan.price_minor <= 0:
            raise AppError(
                "this plan is no longer on sale, please choose another", HTTPStatus.NOT_FOUND
            )
        membership_state = state_of(membership, today)
        terms = membership_state.renewal_terms(membership, plan.duration_days, today)
        renewed_from_membership_id = (
            membership.id if membership_state.status == MembershipStatus.ACTIVE else None
        )

        payment = await self.payment_gateway.create_checkout(
            plan.price_minor, plan.currency, plan_name=plan.name
        )
        if payment.status == PaymentStatus.DECLINED:
            raise AppError("payment was declined", HTTPStatus.PAYMENT_REQUIRED)
        if payment.status != PaymentStatus.PENDING:
            raise AppError("payment could not be started", HTTPStatus.PAYMENT_REQUIRED)

        # Do not change the current membership while Checkout is outstanding.
        # On a successful webhook, this row becomes active and its precomputed
        # renewal dates take effect.
        membership = Membership(
            user_id=user_id,
            plan_id=plan.id,
            status=MembershipStatus.PENDING,
            starts_on=terms.starts_on,
            ends_on=terms.ends_on,
            payment_reference=payment.reference,
            stripe_session_id=payment.reference,
            renewed_from_membership_id=renewed_from_membership_id,
        )
        session.add(membership)
        await self.save(session, commit=commit)
        return PurchaseResult(membership=membership, plan=plan, payment=payment)

    async def lock_member(self, session: AsyncSession, user_id: UUID) -> int:
        """Lock this member until the transaction ends and return their next version.

        The upsert row-locks the member's ``member_versions`` row, so two changes to the same
        member run one after the other. The returned number versions the Redis snapshot.
        """
        return await session.scalar(
            insert(MemberVersion)
            .values(user_id=user_id, version=1)
            .on_conflict_do_update(
                index_elements=[MemberVersion.user_id],
                set_={"version": MemberVersion.version + 1},
            )
            .returning(MemberVersion.version)
        )

    async def current_membership(self, session: AsyncSession, user_id: UUID) -> Membership | None:
        """The active membership that ends last (today or later, in UTC), with its plan."""
        return await session.scalar(
            select(Membership)
            .where(
                Membership.user_id == user_id,
                Membership.status == MembershipStatus.ACTIVE,
                Membership.ends_on >= utc_today(),
            )
            .options(selectinload(Membership.plan).selectinload(MembershipPlan.entitlements))
            .order_by(Membership.ends_on.desc(), Membership.id.desc())
            .limit(1)
        )

    async def member_state(
        self, session: AsyncSession, user_id: UUID, version: int | None = None
    ) -> MemberState:
        """Capture the member's snapshot. Without ``version`` (the internal refill endpoint)
        the stored version is read rather than raised."""
        if version is None:
            version = (
                await session.scalar(
                    select(MemberVersion.version).where(MemberVersion.user_id == user_id)
                )
                or 0
            )
        current = await self.current_membership(session, user_id)
        return MemberState(
            user_id=user_id,
            version=version,
            membership=membership_snapshot(user_id, current),
            plan=current.plan if current is not None else None,
        )

    async def booking_membership(
        self, session: AsyncSession, user_id: UUID, on_date: date
    ) -> Membership | None:
        """Load the current membership and its plan rules without lazy database access."""
        return await session.scalar(
            select(Membership)
            .where(
                Membership.user_id == user_id,
                Membership.status == MembershipStatus.ACTIVE,
                Membership.starts_on <= on_date,
                Membership.ends_on >= on_date,
            )
            .options(selectinload(Membership.plan).selectinload(MembershipPlan.entitlements))
            .order_by(Membership.ends_on.desc(), Membership.id.desc())
            .limit(1)
        )

    async def has_active_membership(
        self, session: AsyncSession, user_id: UUID, on_date: date | None = None
    ) -> bool:
        active_date = on_date or utc_today()
        statement = select(Membership.id).where(
            Membership.user_id == user_id,
            Membership.status == MembershipStatus.ACTIVE,
            Membership.starts_on <= active_date,
            Membership.ends_on >= active_date,
        )
        return await session.scalar(statement) is not None

    async def has_pending_membership(self, session: AsyncSession, user_id: UUID) -> bool:
        return (
            await session.scalar(
                select(Membership.id).where(
                    Membership.user_id == user_id,
                    Membership.status == MembershipStatus.PENDING,
                )
            )
            is not None
        )

    async def has_entitlement(
        self,
        session: AsyncSession,
        user_id: UUID,
        entitlement: MembershipEntitlement,
        on_date: date | None = None,
    ) -> bool:
        active_date = on_date or utc_today()
        statement = (
            select(Membership.id)
            .join(PlanEntitlement, PlanEntitlement.plan_id == Membership.plan_id)
            .where(
                Membership.user_id == user_id,
                Membership.status == MembershipStatus.ACTIVE,
                Membership.starts_on <= active_date,
                Membership.ends_on >= active_date,
                PlanEntitlement.entitlement == entitlement,
            )
        )
        return await session.scalar(statement) is not None
