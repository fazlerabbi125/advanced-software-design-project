"""Access schema: access logs and denied scanner attempts.

The access service's own tables, taken out of the Part 1 schema. access_logs.member_id and
access_logs.performed_by_staff_id no longer reference users (they live in identity's
database). Zone occupancy and VIP waiting lists stay in Redis, as in Part 1.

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

ACCESS_EVENTS = ("check_in", "check_out", "manual_check_in")
ACCESS_ZONES = ("gym_floor", "vip_sauna", "vip_massage", "vip_cold_plunge")
DENIED_REASONS = ("low_confidence", "unknown_template", "access_denied", "zone_full")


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
    op.create_table(
        "access_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.String(length=15), nullable=False),
        sa.Column("zone", sa.String(length=150), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=50), nullable=False),
        sa.Column("performed_by_staff_id", sa.Uuid(), nullable=True),
        sa.Column("staff_reason", sa.String(length=255), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            f"event IN ({quoted(ACCESS_EVENTS)})", name="ck_access_logs_access_event"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_access_logs"),
    )
    op.create_index("ix_access_logs_member_id", "access_logs", ["member_id"])
    op.create_index("ix_access_logs_occurred_at", "access_logs", ["occurred_at"])
    op.create_index(
        "ix_access_logs_performed_by_staff_id", "access_logs", ["performed_by_staff_id"]
    )

    op.create_table(
        "denied_access_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("biometric_template_id", sa.Uuid(), nullable=False),
        sa.Column("scanner_key_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("zone", sa.String(length=15), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        *timestamps(),
        sa.CheckConstraint(
            f"zone IN ({quoted(ACCESS_ZONES)})", name="ck_denied_access_attempts_access_zone"
        ),
        sa.CheckConstraint(
            f"reason IN ({quoted(DENIED_REASONS)})",
            name="ck_denied_access_attempts_denied_access_reason",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_denied_access_attempts"),
    )
    op.create_index(
        "ix_denied_access_attempts_biometric_template_id",
        "denied_access_attempts",
        ["biometric_template_id"],
    )
    op.create_index(
        "ix_denied_access_attempts_scanner_key_fingerprint",
        "denied_access_attempts",
        ["scanner_key_fingerprint"],
    )
    op.create_index(
        "ix_denied_access_attempts_occurred_at", "denied_access_attempts", ["occurred_at"]
    )


def downgrade() -> None:
    op.drop_table("denied_access_attempts")
    op.drop_table("access_logs")
