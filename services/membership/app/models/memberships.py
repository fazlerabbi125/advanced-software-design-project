from __future__ import annotations

from datetime import date
from enum import StrEnum
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import ASYNC_CASCADE, Base, IdMixin, TimestampMixin, enum_values


class MembershipStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    PENDING = "pending"
    CANCELLED = "cancelled"


class MembershipEntitlement(StrEnum):
    GYM_FLOOR_ACCESS = "gym_floor_access"
    CLASS_BOOKING = "class_booking"
    POOL_BOOKING = "pool_booking"
    REFRESHMENTS = "refreshments"
    PERSONAL_TRAINING = "personal_training"
    TRAINING_PLANS = "training_plans"
    VIP_AREA_ACCESS = "vip_area_access"


class MembershipPlan(Base, IdMixin, TimestampMixin):
    __tablename__ = "membership_plans"
    __table_args__ = (
        sa.CheckConstraint("booking_window_days >= 0", name="booking_window_nonnegative"),
        sa.CheckConstraint("weekly_booking_limit >= 0", name="weekly_limit_nonnegative"),
        sa.Index("uq_membership_plans_name_ci", sa.func.lower(sa.column("name")), unique=True),
    )

    name: Mapped[str] = mapped_column(sa.String(100))
    is_active: Mapped[bool] = mapped_column(default=True)
    price_minor: Mapped[int] = mapped_column(sa.Integer)
    currency: Mapped[str] = mapped_column(sa.String(3), default="EUR", server_default="EUR")
    duration_days: Mapped[int] = mapped_column(default=30, server_default="30")
    booking_window_days: Mapped[int] = mapped_column(default=2, server_default="2")
    weekly_booking_limit: Mapped[int] = mapped_column(default=3, server_default="3")
    # Raised by SQLAlchemy on every UPDATE; the membership:plan Redis snapshot stores it so an
    # older snapshot write can never replace a newer one.
    version: Mapped[int] = mapped_column(server_default="1")
    memberships: Mapped[list[Membership]] = relationship(back_populates="plan")
    entitlements: Mapped[list[PlanEntitlement]] = relationship(
        back_populates="plan", cascade=ASYNC_CASCADE, passive_deletes=True
    )

    __mapper_args__ = {"version_id_col": version}


class PlanEntitlement(Base, IdMixin, TimestampMixin):
    __tablename__ = "plan_entitlements"
    __table_args__ = (sa.UniqueConstraint("plan_id", "entitlement"),)

    plan_id: Mapped[int] = mapped_column(
        sa.ForeignKey("membership_plans.id", ondelete="CASCADE"), index=True
    )
    entitlement: Mapped[MembershipEntitlement] = mapped_column(
        sa.Enum(
            MembershipEntitlement,
            name="membership_entitlement",
            native_enum=False,
            create_constraint=True,
            values_callable=enum_values,
        )
    )
    plan: Mapped[MembershipPlan] = relationship(back_populates="entitlements")


class Membership(Base, IdMixin, TimestampMixin):
    __tablename__ = "memberships"

    # The member's id from the identity service. Not a foreign key: users live in identity's
    # own database.
    user_id: Mapped[UUID] = mapped_column(sa.Uuid(as_uuid=True), index=True)
    plan_id: Mapped[int] = mapped_column(sa.ForeignKey("membership_plans.id", ondelete="RESTRICT"))
    status: Mapped[MembershipStatus] = mapped_column(
        sa.Enum(
            MembershipStatus,
            name="membership_status",
            native_enum=False,
            create_constraint=True,
            values_callable=enum_values,
        ),
        default=MembershipStatus.ACTIVE,
    )
    starts_on: Mapped[date] = mapped_column(sa.Date)
    ends_on: Mapped[date] = mapped_column(sa.Date, index=True)
    payment_reference: Mapped[str | None] = mapped_column(sa.String(255), unique=True)
    stripe_session_id: Mapped[str | None] = mapped_column(sa.String(255), unique=True)
    renewed_from_membership_id: Mapped[int | None] = mapped_column(
        sa.ForeignKey("memberships.id", ondelete="SET NULL")
    )
    plan: Mapped[MembershipPlan] = relationship(back_populates="memberships")
    stripe_events: Mapped[list[StripeEvent]] = relationship(
        back_populates="membership", cascade=ASYNC_CASCADE, passive_deletes=True
    )


class StripeEvent(Base, IdMixin, TimestampMixin):
    """A verified Stripe event processed by this API.

    The Stripe event ID is the idempotency key. A successful Checkout event is
    recorded in the same transaction that activates its pending membership.
    """

    __tablename__ = "stripe_events"

    stripe_event_id: Mapped[str] = mapped_column(sa.String(255), unique=True)
    membership_id: Mapped[int] = mapped_column(
        sa.ForeignKey("memberships.id", ondelete="CASCADE"), index=True
    )
    membership: Mapped[Membership] = relationship(back_populates="stripe_events")


class MemberVersion(Base):
    """One row per member, bumped by every membership change for that member.

    The upsert that bumps it also row-locks it until the transaction ends, so changes for one
    member run one after another (Part 1 locked the member's ``users`` row, which now lives in
    identity's database). The number is stored with the member's Redis snapshot.
    """

    __tablename__ = "member_versions"

    user_id: Mapped[UUID] = mapped_column(sa.Uuid(as_uuid=True), primary_key=True)
    version: Mapped[int] = mapped_column(sa.BigInteger)
