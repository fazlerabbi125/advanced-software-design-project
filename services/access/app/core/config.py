from functools import lru_cache

from pydantic import Field

from app.shared.constants import VIP_ROOM_CAPACITY
from shared.settings import ServiceSettings


class Settings(ServiceSettings):
    app_name: str = "BFS Gym access service"
    # This service's own database on the shared Postgres server.
    postgres_db: str = "bfs_access"

    biometric_min_confidence: float = Field(default=0.80, ge=0, le=1)
    vip_room_capacity: int = Field(default=VIP_ROOM_CAPACITY, gt=0)
    # Secret key of each face-recognition door scanner, mapped to the zone its door opens.
    scanner_device_keys: dict[str, str] = Field(default_factory=dict)
    # Where to ask identity and membership when their Redis snapshot is missing.
    identity_service_url: str = "http://identity:8000"
    membership_service_url: str = "http://membership:8000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
