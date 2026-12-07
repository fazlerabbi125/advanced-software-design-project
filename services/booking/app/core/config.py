from functools import lru_cache

from shared.settings import ServiceSettings


class Settings(ServiceSettings):
    app_name: str = "BFS Gym booking service"
    # This service's own database on the shared Postgres server.
    postgres_db: str = "bfs_booking"

    # Run the waitlist-offer and no-show jobs in this process. Turn off in all but one
    # process when running several booking instances.
    enable_booking_jobs: bool = True
    # Where to ask membership when its Redis snapshot is missing.
    membership_service_url: str = "http://membership:8000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
