from functools import lru_cache
from typing import Final

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings
from sqlalchemy import URL


class AuthSettings(BaseSettings):
    """What every service needs to check an access token or an internal call.

    Kept separate from ``ServiceSettings`` so ``shared.auth`` can read it without knowing
    which service it runs in. Every service must be given the same values.
    """

    jwt_access_secret_key: SecretStr
    jwt_algorithm: Final[str] = "HS256"
    jwt_issuer: str | None = None
    jwt_audience: str | None = None
    internal_service_token: SecretStr


@lru_cache
def get_auth_settings() -> AuthSettings:
    return AuthSettings()


class ServiceSettings(AuthSettings):
    """Base for each service's ``app/core/config.py``. A service subclasses it, sets a default
    ``postgres_db`` (its own database) and adds the fields only it needs."""

    app_name: str = "BFS Gym"
    enable_debug: bool = False
    database_driver: Final[str] = "postgresql+asyncpg"
    postgres_host: str
    postgres_port: int = 5432
    postgres_db: str
    postgres_user: str
    postgres_password: SecretStr
    # asyncpg's ssl mode, e.g. "disable" for a local Postgres on Windows where the default
    # SSL negotiation crashes OpenSSL ("no OPENSSL_Applink"). Unset keeps asyncpg's default.
    postgres_ssl: str | None = None
    cache_redis_url: str
    cors_allow_origins: list[str] = Field(default_factory=list)

    @property
    def sqlalchemy_url(self) -> URL:
        return URL.create(
            drivername=self.database_driver,
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
            query={"ssl": self.postgres_ssl} if self.postgres_ssl else {},
        )

    @property
    def sqlalchemy_url_string(self) -> str:
        return self.sqlalchemy_url.render_as_string(hide_password=False)
