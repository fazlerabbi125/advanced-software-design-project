"""Booking's local copy of equipment units (a read model).

The equipment service owns units and their faults. Booking keeps this small copy in its
own database because its queries join timetable sessions to units (moving slots after a
fault, counting a member's slots per equipment type, hiding slots on broken units). The
copy is kept up to date by the equipment events handled in app.events, so booking never
reads the equipment service's database and keeps working while equipment is down.
"""

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class EquipmentUnit(Base):
    __tablename__ = "equipment_units"

    # The same id as in the equipment service: set from the event, never generated here.
    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(sa.String(150))
    # Units of the same type can stand in for each other when one leaves service.
    equipment_type: Mapped[str] = mapped_column(sa.String(50), index=True)
    in_service: Mapped[bool] = mapped_column(default=True, server_default=sa.true())
