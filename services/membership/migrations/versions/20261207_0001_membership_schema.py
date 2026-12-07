"""Membership schema: plans, entitlements, memberships, Stripe events and member versions.

Consolidates the Part 1 migration chain (0001-0014) for the membership service's own tables,
keeping the Part 1 constraint and index names, and seeds the Part 1 plans. memberships.user_id
no longer references users (they live in identity's database). Adds membership_plans.version
and member_versions for Redis snapshots and per-member locking.

Revision ID: 20261207_0001
Revises:
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTITLEMENTS = (
    "gym_floor_access",
    "class_booking",
    "pool_booking",
    "refreshments",
    "personal_training",
    "training_plans",
    "vip_area_access",
)
# The plans Part 1 shipped with: (name, price in cents, booking window, weekly limit, entitlements)
SEED_PLANS = (
    ("Basic", 3000, 2, 3, ("gym_floor_access",)),
    ("Standard", 4500, 3, 5, ("gym_floor_access", "class_booking", "pool_booking")),
    ("Premium", 7000, 7, 10, ENTITLEMENTS),
)


def timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def quoted(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def upgrade() -> None:
    plans = op.create_table(
        "membership_plans",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("price_minor", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="EUR", nullable=False),
        sa.Column("duration_days", sa.Integer(), server_default="30", nullable=False),
        sa.Column("booking_window_days", sa.Integer(), server_default="2", nullable=False),
        sa.Column("weekly_booking_limit", sa.Integer(), server_default="3", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        *timestamps(),
        sa.CheckConstraint("booking_window_days >= 0", name="booking_window_nonnegative"),
        sa.CheckConstraint("weekly_booking_limit >= 0", name="weekly_limit_nonnegative"),
        sa.CheckConstraint("duration_days > 0", name="ck_membership_plans_duration_days_positive"),
        sa.CheckConstraint("price_minor >= 0", name="ck_membership_plans_price_minor_non_negative"),
        sa.PrimaryKeyConstraint("id", name="pk_membership_plans"),
    )
    op.create_index(
        "uq_membership_plans_name_ci",
        "membership_plans",
        [sa.text("lower(name)")],
        unique=True,
    )
    entitlements = op.create_table(
        "plan_entitlements",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("plan_id", sa.Integer(), nullable=False),
        sa.Column("entitlement", sa.String(length=17), nullable=False),
        *timestamps(),
        sa.CheckConstraint(
            f"entitlement IN ({quoted(ENTITLEMENTS)})",
            name="ck_plan_entitlements_membership_entitlement",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["membership_plans.id"],
            name="fk_plan_entitlements_plan_id_membership_plans",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_plan_entitlements"),
        sa.UniqueConstraint("plan_id", "entitlement", name="uq_plan_entitlements_plan_id"),
    )
    op.create_index("ix_plan_entitlements_plan_id", "plan_entitlements", ["plan_id"])
    op.create_table(
        "memberships",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=9), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column("payment_reference", sa.String(length=255), nullable=True),
        sa.Column("stripe_session_id", sa.String(length=255), nullable=True),
        sa.Column("renewed_from_membership_id", sa.Integer(), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "status IN ('active', 'expired', 'pending', 'cancelled')",
            name="ck_memberships_membership_status",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["membership_plans.id"],
            name="fk_memberships_plan_id_membership_plans",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["renewed_from_membership_id"],
            ["memberships.id"],
            name="fk_memberships_renewed_from_membership_id_memberships",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_memberships"),
        sa.UniqueConstraint("payment_reference", name="uq_memberships_payment_reference"),
        sa.UniqueConstraint("stripe_session_id", name="uq_memberships_stripe_session_id"),
    )
    op.create_index("ix_memberships_ends_on", "memberships", ["ends_on"])
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_table(
        "stripe_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("stripe_event_id", sa.String(length=255), nullable=False),
        sa.Column("membership_id", sa.Integer(), nullable=False),
        *timestamps(),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["memberships.id"],
            name="fk_stripe_events_membership_id_memberships",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_stripe_events"),
        sa.UniqueConstraint("stripe_event_id", name="uq_stripe_events_stripe_event_id"),
    )
    op.create_index("ix_stripe_events_membership_id", "stripe_events", ["membership_id"])
    op.create_table(
        "member_versions",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", name="pk_member_versions"),
    )

    connection = op.get_bind()
    for name, price, window, limit, plan_entitlements in SEED_PLANS:
        plan_id = connection.execute(
            sa.insert(plans)
            .values(
                name=name,
                is_active=True,
                price_minor=price,
                currency="EUR",
                duration_days=30,
                booking_window_days=window,
                weekly_booking_limit=limit,
            )
            .returning(plans.c.id)
        ).scalar_one()
        connection.execute(
            sa.insert(entitlements),
            [{"plan_id": plan_id, "entitlement": item} for item in plan_entitlements],
        )


def downgrade() -> None:
    op.drop_table("member_versions")
    op.drop_index("ix_stripe_events_membership_id", table_name="stripe_events")
    op.drop_table("stripe_events")
    op.drop_index("ix_memberships_user_id", table_name="memberships")
    op.drop_index("ix_memberships_ends_on", table_name="memberships")
    op.drop_table("memberships")
    op.drop_index("ix_plan_entitlements_plan_id", table_name="plan_entitlements")
    op.drop_table("plan_entitlements")
    op.drop_index("uq_membership_plans_name_ci", table_name="membership_plans")
    op.drop_table("membership_plans")
