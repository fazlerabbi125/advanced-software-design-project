from redis.asyncio import Redis
from redis.exceptions import RedisError


class RedisClientProvider:
    """Creates one Redis client per process on first use and closes it on shutdown."""

    def __init__(self, url: str) -> None:
        self.url = url
        self._client: Redis | None = None

    def get(self) -> Redis:
        if self._client is None:
            self._client = Redis.from_url(self.url, decode_responses=True)
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def is_available(self) -> bool:
        try:
            return bool(await self.get().ping())
        except (OSError, RedisError, ValueError):
            return False
