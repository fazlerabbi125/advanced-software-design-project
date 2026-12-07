"""Identity's Redis snapshots and internal endpoints (need Postgres and Redis)."""

from uuid import uuid4

import httpx

from app.core.database import get_db_session
from app.core.redis import get_redis_client
from app.events import IdentityPublisher
from app.main import app
from app.models import Base, User, UserRole
from app.modules.auth.service import AuthService
from app.shared.constants import IDENTITY_EVENT_STREAM
from shared.snapshots import identity_template_key, identity_user_key, read_snapshot
from shared.testing import DatabaseTestCase, RedisTestCase

INTERNAL = {"X-Internal-Token": "test-internal-token"}


class IdentitySnapshotTests(DatabaseTestCase, RedisTestCase):
    metadata = Base.metadata

    async def asyncSetUp(self) -> None:
        await RedisTestCase.asyncSetUp(self)
        await DatabaseTestCase.asyncSetUp(self)
        self.publisher = IdentityPublisher(self.redis)

    async def asyncTearDown(self) -> None:
        app.dependency_overrides.clear()
        await DatabaseTestCase.asyncTearDown(self)
        await RedisTestCase.asyncTearDown(self)

    async def register(self) -> User:
        async with self.sessions() as session:
            return await AuthService(self.publisher).register(
                session, "ann@example.com", "a-long-test-password", "Ann", None
            )

    async def test_registration_writes_user_and_template_snapshots_and_an_event(self) -> None:
        user = await self.register()
        self.assertEqual(
            await read_snapshot(self.redis, identity_user_key(user.id)),
            {"user_id": str(user.id), "is_active": True, "role": "member"},
        )
        template_id = user.member_profile.biometric_template_id
        self.assertEqual(
            await read_snapshot(self.redis, identity_template_key(template_id)),
            {"user_id": str(user.id)},
        )
        events = await self.redis.xrange(IDENTITY_EVENT_STREAM)
        self.assertEqual([fields["type"] for _, fields in events], ["UserRegistered"])

    async def test_role_change_replaces_the_snapshot_with_the_newer_version(self) -> None:
        user = await self.register()
        async with self.sessions() as session:
            stored = await session.get(User, user.id)
            stored.role = UserRole.STAFF
            await session.commit()
            self.assertEqual(stored.version, 2)
            await self.publisher.user_changed(stored)
        await self.publisher.user_changed(user)  # an older write arriving late is ignored
        snapshot = await read_snapshot(self.redis, identity_user_key(user.id))
        self.assertEqual(snapshot["role"], "staff")

    async def client(self) -> httpx.AsyncClient:
        async def test_session():
            async with self.sessions() as session:
                yield session

        app.dependency_overrides[get_db_session] = test_session
        app.dependency_overrides[get_redis_client] = lambda: self.redis
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://identity")

    async def test_internal_endpoints_need_the_token_and_refill_missing_keys(self) -> None:
        user = await self.register()
        template_id = user.member_profile.biometric_template_id
        await self.redis.delete(identity_user_key(user.id), identity_template_key(template_id))
        async with await self.client() as client:
            self.assertEqual((await client.get(f"/internal/users/{user.id}")).status_code, 401)
            response = await client.get(f"/internal/users/{user.id}", headers=INTERNAL)
            self.assertEqual(response.json()["role"], "member")
            response = await client.get(f"/internal/templates/{template_id}", headers=INTERNAL)
            self.assertEqual(response.json(), {"user_id": str(user.id)})
            missing = await client.get(f"/internal/templates/{uuid4()}", headers=INTERNAL)
            self.assertEqual(missing.status_code, 404)
        self.assertIsNotNone(await read_snapshot(self.redis, identity_user_key(user.id)))
        self.assertIsNotNone(await read_snapshot(self.redis, identity_template_key(template_id)))

    async def test_internal_paths_are_not_in_the_public_openapi(self) -> None:
        paths = app.openapi()["paths"]
        self.assertTrue(all(not path.startswith("/internal") for path in paths))
        self.assertIn("/api/v1/auth/register", paths)
