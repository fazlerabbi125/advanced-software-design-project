"""Test helpers shared by every service's test suite.

- ``DatabaseTestCase`` creates a throwaway Postgres schema per test inside the database named
  by ``BFS_TEST_DATABASE_URL`` (skipped when it is not set).
- ``RedisTestCase`` uses a real Redis, database 15 by default (``BFS_TEST_REDIS_URL``), and
  is skipped when Redis is not reachable.
"""

import os
import unittest
from typing import ClassVar
from uuid import uuid4

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from shared.constants import INTERNAL_TOKEN_HEADER

TEST_REDIS_URL = os.environ.get("BFS_TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
TEST_DATABASE_URL = os.environ.get("BFS_TEST_DATABASE_URL")

# Values for importing a service's settings in tests. They are never used to connect.
TEST_ENVIRONMENT = {
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_USER": "unused",
    "POSTGRES_PASSWORD": "unused",
    "CACHE_REDIS_URL": TEST_REDIS_URL,
    "JWT_ACCESS_SECRET_KEY": "test-only-access-secret-0123456789abcdef",
    "JWT_REFRESH_SECRET_KEY": "test-only-refresh-secret-0123456789abcd",
    "JWT_ISSUER": "test-issuer",
    "JWT_AUDIENCE": "test-audience",
    "INTERNAL_SERVICE_TOKEN": "test-internal-token",
}


def apply_test_environment(**extra: str) -> None:
    """Set test settings unless the developer already provided real ones."""
    for key, value in {**TEST_ENVIRONMENT, **extra}.items():
        os.environ.setdefault(key, value)


def internal_headers() -> dict[str, str]:
    """Header for calling /internal endpoints with the token in effect (CI may set its own)."""
    return {INTERNAL_TOKEN_HEADER: os.environ["INTERNAL_SERVICE_TOKEN"]}


class RedisTestCase(unittest.IsolatedAsyncioTestCase):
    """Empties the test Redis database before and after each test."""

    async def asyncSetUp(self) -> None:
        self.redis = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
        try:
            await self.redis.ping()
        except (OSError, RedisError) as error:
            await self.redis.aclose()
            self.skipTest(f"Redis not reachable at {TEST_REDIS_URL}: {error}")
        await self.redis.flushdb()

    async def asyncTearDown(self) -> None:
        await self.redis.flushdb()
        await self.redis.aclose()


@unittest.skipUnless(TEST_DATABASE_URL, "set a disposable BFS_TEST_DATABASE_URL")
class DatabaseTestCase(unittest.IsolatedAsyncioTestCase):
    """Each test gets its own schema in the test database, dropped afterwards."""

    metadata: ClassVar[MetaData]

    async def asyncSetUp(self) -> None:
        url = TEST_DATABASE_URL or ""
        self.schema = "test_" + uuid4().hex
        self.admin = create_async_engine(url)
        async with self.admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))
        self.engine = create_async_engine(
            url,
            connect_args={"server_settings": {"search_path": self.schema, "timezone": "UTC"}},
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(self.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()
        async with self.admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{self.schema}" CASCADE'))
        await self.admin.dispose()
