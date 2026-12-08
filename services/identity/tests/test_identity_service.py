"""Identity service behaviour against a throwaway Postgres schema (BFS_TEST_DATABASE_URL)."""

from http import HTTPStatus

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Base, RefreshToken, User
from app.models.members import MemberProfile
from app.modules.auth.service import AuthService
from shared.exceptions import AppError
from shared.testing import DatabaseTestCase

PASSWORD = "a-long-test-password"


class RecordingPublisher:
    """Stands in for IdentityPublisher so these tests only need Postgres."""

    def __init__(self) -> None:
        self.registered: list[tuple[User, MemberProfile]] = []

    async def user_registered(self, user: User, profile: MemberProfile) -> None:
        self.registered.append((user, profile))


class AuthServiceDatabaseTests(DatabaseTestCase):
    metadata = Base.metadata

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.publisher = RecordingPublisher()

    def auth(self, session: AsyncSession) -> AuthService:
        return AuthService(session, self.publisher)

    async def register(self, email: str = "ann@example.com") -> User:
        async with self.sessions() as session:
            return await self.auth(session).register(email, PASSWORD, "Ann", None)

    async def count_users(self) -> int:
        async with self.sessions() as session:
            return await session.scalar(select(func.count(User.id)))

    async def test_register_saves_user_and_profile_in_one_commit(self) -> None:
        user = await self.register()
        async with self.sessions() as session:
            stored = await session.scalar(
                select(User).where(User.id == user.id).options(selectinload(User.member_profile))
            )
        self.assertEqual(stored.member_profile.name, "Ann")
        self.assertEqual(stored.version, 1)
        self.assertEqual(len(self.publisher.registered), 1)

    async def test_duplicate_email_is_a_conflict_and_saves_nothing_more(self) -> None:
        await self.register("ann@example.com")
        with self.assertRaises(AppError) as raised:
            await self.register("  ANN@example.com ")
        self.assertEqual(raised.exception.status_code, HTTPStatus.CONFLICT)
        self.assertEqual(await self.count_users(), 1)
        self.assertEqual(len(self.publisher.registered), 1)

    async def test_register_without_commit_is_undone_by_a_rollback(self) -> None:
        async with self.sessions() as session:
            await self.auth(session).register(
                "bob@example.com", PASSWORD, "Bob", None, commit=False
            )
            await session.rollback()
        self.assertEqual(await self.count_users(), 0)
        self.assertEqual(self.publisher.registered, [])

    async def test_login_stores_a_refresh_token(self) -> None:
        await self.register()
        async with self.sessions() as session:
            tokens = await self.auth(session).login("ann@example.com", PASSWORD)
        self.assertTrue(tokens.access_token and tokens.refresh_token)
        async with self.sessions() as session:
            self.assertEqual(await session.scalar(select(func.count(RefreshToken.id))), 1)

    async def test_wrong_password_is_unauthorised(self) -> None:
        await self.register()
        async with self.sessions() as session:
            with self.assertRaises(AppError) as raised:
                await self.auth(session).login("ann@example.com", "not-the-password")
        self.assertEqual(raised.exception.status_code, HTTPStatus.UNAUTHORIZED)

    async def test_refresh_rotation_revokes_the_old_token_in_the_same_commit(self) -> None:
        await self.register()
        async with self.sessions() as session:
            first = await self.auth(session).login("ann@example.com", PASSWORD)
        async with self.sessions() as session:
            second = await self.auth(session).rotate_refresh_token(first.refresh_token)
        self.assertNotEqual(first.refresh_token, second.refresh_token)
        async with self.sessions() as session:
            revoked = await session.scalar(
                select(func.count(RefreshToken.id)).where(RefreshToken.revoked_at.is_not(None))
            )
            self.assertEqual(revoked, 1)
            with self.assertRaises(AppError) as raised:
                await self.auth(session).rotate_refresh_token(first.refresh_token)
        self.assertEqual(raised.exception.status_code, HTTPStatus.UNAUTHORIZED)
