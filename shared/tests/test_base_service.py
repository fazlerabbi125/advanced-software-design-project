import unittest
from unittest.mock import AsyncMock

from sqlalchemy.exc import IntegrityError

from shared.base_service import BaseService


def mock_session() -> AsyncMock:
    session = AsyncMock()
    session.commit = AsyncMock()
    session.flush = AsyncMock()
    session.rollback = AsyncMock()
    return session


class BaseServiceSaveTests(unittest.IsolatedAsyncioTestCase):
    async def test_save_commits_by_default(self) -> None:
        session = mock_session()
        await BaseService().save(session)
        session.commit.assert_awaited_once()
        session.flush.assert_not_awaited()
        session.rollback.assert_not_awaited()

    async def test_save_without_commit_only_flushes(self) -> None:
        session = mock_session()
        await BaseService().save(session, commit=False)
        session.flush.assert_awaited_once()
        session.commit.assert_not_awaited()

    async def test_failed_commit_rolls_back_and_re_raises(self) -> None:
        session = mock_session()
        session.commit.side_effect = IntegrityError("INSERT", {}, Exception("duplicate"))
        with self.assertRaises(IntegrityError):
            await BaseService().save(session)
        session.rollback.assert_awaited_once()

    async def test_failed_flush_rolls_back_and_re_raises(self) -> None:
        session = mock_session()
        session.flush.side_effect = RuntimeError("database went away")
        with self.assertRaises(RuntimeError):
            await BaseService().save(session, commit=False)
        session.rollback.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
