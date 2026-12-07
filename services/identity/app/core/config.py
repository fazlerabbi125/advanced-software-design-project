from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr

from app.shared.constants import MAX_BIOMETRIC_IMAGE_BYTES
from shared.settings import ServiceSettings


class Settings(ServiceSettings):
    app_name: str = "BFS Gym identity service"
    # This service's own database on the shared Postgres server.
    postgres_db: str = "bfs_identity"

    # Identity is the only service that signs tokens, so only it needs the refresh secret.
    jwt_refresh_secret_key: SecretStr
    jwt_access_expiration: int = int(timedelta(minutes=15).total_seconds())
    jwt_refresh_expiration: int = int(timedelta(days=7).total_seconds())

    upload_root: Path
    biometric_image_max_bytes: int = MAX_BIOMETRIC_IMAGE_BYTES
    biometric_image_min_width: int = Field(default=300, ge=1)
    biometric_image_min_height: int = Field(default=300, ge=1)
    biometric_image_min_brightness: float = Field(default=50, ge=0, le=255)
    biometric_image_max_brightness: float = Field(default=205, ge=0, le=255)
    biometric_image_min_blur_variance: float = Field(default=100, ge=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
