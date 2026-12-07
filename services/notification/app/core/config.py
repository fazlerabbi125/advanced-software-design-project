from functools import lru_cache

from shared.settings import ServiceSettings


class Settings(ServiceSettings):
    app_name: str = "BFS Gym notification service"
    # This service's own database on the shared Postgres server.
    postgres_db: str = "bfs_notification"


@lru_cache
def get_settings() -> Settings:
    return Settings()
