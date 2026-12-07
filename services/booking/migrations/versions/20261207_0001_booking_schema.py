"""Booking schema: equipment unit copy, timetable sessions, bookings and waiting lists.

The booking service's own tables, taken out of the Part 1 schema. bookings.user_id and
waitlist_entries.user_id no longer reference users (they live in identity's database).
equipment_units is booking's local copy of the equipment service's units, filled from
equipment events, so its ids come from equipment and are not generated here.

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

RESOURCE_TYPES = ("class", "pool", "personal_training", "equipment")
BOOKING_STATUSES = ("confirmed", "cancelled", "checked_in", "no_show")
WAITLIST_STATUSES = ("waiting", "offered", "accepted", "expired")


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
        "equipment_units",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("equipment_type", sa.String(length=50), nullable=False),
        sa.Column("in_service", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_equipment_units"),
    )
    op.create_index("ix_equipment_units_equipment_type", "equipment_units", ["equipment_type"])

    op.create_table(
        "timetable_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("resource_name", sa.String(length=150), nullable=False),
        sa.Column("resource_type", sa.String(length=17), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("allocated_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("station_count", sa.Integer(), nullable=True),
        sa.Column("equipment_unit_id", sa.Integer(), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            f"resource_type IN ({quoted(RESOURCE_TYPES)})",
            name="ck_timetable_sessions_booking_resource_type",
        ),
        sa.CheckConstraint("capacity > 0", name="ck_timetable_sessions_capacity_positive"),
        sa.CheckConstraint(
            "allocated_count >= 0 AND allocated_count <= capacity",
            name="ck_timetable_sessions_allocated_within_capacity",
        ),
        sa.CheckConstraint("ends_at > starts_at", name="ck_timetable_sessions_ends_after_start"),
        sa.ForeignKeyConstraint(
            ["equipment_unit_id"],
            ["equipment_units.id"],
            name="fk_timetable_sessions_equipment_unit_id_equipment_units",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_timetable_sessions"),
    )
    op.create_index("ix_timetable_sessions_resource_name", "timetable_sessions", ["resource_name"])
    op.create_index("ix_timetable_sessions_starts_at", "timetable_sessions", ["starts_at"])
    op.create_index(
        "ix_timetable_sessions_equipment_unit_id", "timetable_sessions", ["equipment_unit_id"]
    )

    op.create_table(
        "bookings",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("resource_name", sa.String(length=150), nullable=False),
        sa.Column("resource_type", sa.String(length=17), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("timetable_session_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        *timestamps(),
        sa.CheckConstraint(
            f"resource_type IN ({quoted(RESOURCE_TYPES)})",
            name="ck_bookings_booking_resource_type",
        ),
        sa.CheckConstraint(
            f"status IN ({quoted(BOOKING_STATUSES)})", name="ck_bookings_booking_status"
        ),
        sa.ForeignKeyConstraint(
            ["timetable_session_id"],
            ["timetable_sessions.id"],
            name="fk_bookings_timetable_session_id_timetable_sessions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_bookings"),
        sa.UniqueConstraint("user_id", "resource_name", "starts_at", name="uq_bookings_user_id"),
    )
    op.create_index("ix_bookings_user_id", "bookings", ["user_id"])
    op.create_index("ix_bookings_resource_name", "bookings", ["resource_name"])
    op.create_index("ix_bookings_starts_at", "bookings", ["starts_at"])
    op.create_index("ix_bookings_timetable_session_id", "bookings", ["timetable_session_id"])

    op.create_table(
        "waitlist_entries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("offered_at", sa.DateTime(timezone=True), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            f"status IN ({quoted(WAITLIST_STATUSES)})", name="ck_waitlist_entries_waitlist_status"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["timetable_sessions.id"],
            name="fk_waitlist_entries_session_id_timetable_sessions",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_waitlist_entries"),
        sa.UniqueConstraint("session_id", "user_id", name="uq_waitlist_entries_session_id"),
    )
    op.create_index("ix_waitlist_entries_session_id", "waitlist_entries", ["session_id"])
    op.create_index("ix_waitlist_entries_user_id", "waitlist_entries", ["user_id"])


def downgrade() -> None:
    op.drop_table("waitlist_entries")
    op.drop_table("bookings")
    op.drop_table("timetable_sessions")
    op.drop_table("equipment_units")
