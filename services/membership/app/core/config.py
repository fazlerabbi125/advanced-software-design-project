from functools import lru_cache
from typing import Literal

from pydantic import AnyHttpUrl, SecretStr

from shared.settings import ServiceSettings


class Settings(ServiceSettings):
    app_name: str = "BFS Gym membership service"
    # This service's own database on the shared Postgres server.
    postgres_db: str = "bfs_membership"

    # Use Stripe test keys (sk_test_...) for local development and demos.
    # Production keys must never be committed to the repository.
    stripe_secret_key: SecretStr
    stripe_webhook_secret: SecretStr
    payment_provider: Literal["stripe"] = "stripe"
    stripe_success_url: AnyHttpUrl
    stripe_cancel_url: AnyHttpUrl | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
