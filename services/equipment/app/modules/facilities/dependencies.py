from typing import Annotated

from fastapi import Depends

from app.core.dependencies import RedisClientDep
from app.events import EquipmentPublisher
from app.modules.facilities.service import FacilitiesService
from shared.auth import Caller, UserRole, require_roles


def get_equipment_publisher(redis: RedisClientDep) -> EquipmentPublisher:
    return EquipmentPublisher(redis)


EquipmentPublisherDep = Annotated[EquipmentPublisher, Depends(get_equipment_publisher)]


def get_facilities_service(publisher: EquipmentPublisherDep) -> FacilitiesService:
    return FacilitiesService(publisher)


FacilitiesServiceDep = Annotated[FacilitiesService, Depends(get_facilities_service)]
StaffUser = Annotated[Caller, Depends(require_roles(UserRole.STAFF, UserRole.MANAGER))]
