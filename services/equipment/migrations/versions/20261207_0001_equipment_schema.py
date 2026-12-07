"""Equipment units and fault reports (from monolith migrations 0009 and 0011).

User ids are kept without foreign keys: users live in identity's database.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261207_0001"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "equipment_units",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("equipment_type", sa.String(length=50), nullable=False),
        sa.Column("zone", sa.String(length=100), nullable=False),
        sa.Column("in_service", sa.Boolean(), server_default=sa.true(), nullable=False),
        *timestamps(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_equipment_units")),
    )
    op.create_index(
        op.f("ix_equipment_units_equipment_type"), "equipment_units", ["equipment_type"]
    )
    op.create_index(
        "uq_equipment_units_name_ci", "equipment_units", [sa.text("lower(name)")], unique=True
    )
    op.create_table(
        "equipment_faults",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("unit_id", sa.Integer(), nullable=False),
        sa.Column("reported_by_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=9), nullable=False),
        sa.Column("reviewed_by_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        *timestamps(),
        sa.CheckConstraint(
            "status IN ('reported', 'confirmed', 'dismissed', 'resolved')",
            name="ck_equipment_faults_equipment_fault_status",
        ),
        sa.ForeignKeyConstraint(
            ["unit_id"],
            ["equipment_units.id"],
            name=op.f("fk_equipment_faults_unit_id_equipment_units"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_equipment_faults")),
    )
    for column in ("unit_id", "reported_by_id", "status"):
        op.create_index(op.f(f"ix_equipment_faults_{column}"), "equipment_faults", [column])


def downgrade() -> None:
    op.drop_table("equipment_faults")
    op.drop_table("equipment_units")
