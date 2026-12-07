import os
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import jwt
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from shared.auth import (
    Caller,
    UserRole,
    get_current_caller,
    require_internal_token,
    require_roles,
)
from shared.helpers import utc_now
from shared.settings import get_auth_settings
from tests.support import TEST_AUTH_ENVIRONMENT


def make_token(**overrides: object) -> str:
    now = utc_now()
    payload = {
        "sub": str(uuid4()),
        "role": "member",
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "iss": TEST_AUTH_ENVIRONMENT["JWT_ISSUER"],
        "aud": TEST_AUTH_ENVIRONMENT["JWT_AUDIENCE"],
    }
    payload.update(overrides)
    return jwt.encode(payload, TEST_AUTH_ENVIRONMENT["JWT_ACCESS_SECRET_KEY"], algorithm="HS256")


def bearer(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        environment = patch.dict(os.environ, TEST_AUTH_ENVIRONMENT)
        environment.start()
        self.addCleanup(environment.stop)
        get_auth_settings.cache_clear()
        self.addCleanup(get_auth_settings.cache_clear)

    def assert_unauthorised(self, credentials: HTTPAuthorizationCredentials | None) -> None:
        with self.assertRaises(HTTPException) as context:
            get_current_caller(credentials)
        self.assertEqual(context.exception.status_code, 401)

    def test_valid_token_gives_the_caller(self) -> None:
        user_id = uuid4()
        caller = get_current_caller(bearer(make_token(sub=str(user_id), role="manager")))
        self.assertEqual(caller, Caller(id=user_id, role=UserRole.MANAGER))

    def test_missing_expired_or_wrong_tokens_are_rejected(self) -> None:
        self.assert_unauthorised(None)
        self.assert_unauthorised(bearer(make_token(exp=utc_now() - timedelta(seconds=1))))
        self.assert_unauthorised(bearer(make_token(type="refresh")))
        self.assert_unauthorised(bearer(make_token(aud="another-audience")))
        self.assert_unauthorised(bearer(make_token(role="superuser")))
        self.assert_unauthorised(bearer(make_token() + "tampered"))

    def test_require_roles_allows_listed_roles_only(self) -> None:
        guard = require_roles(UserRole.STAFF, UserRole.MANAGER)
        staff = Caller(id=uuid4(), role=UserRole.STAFF)
        self.assertIs(guard(staff), staff)
        with self.assertRaises(HTTPException) as context:
            guard(Caller(id=uuid4(), role=UserRole.MEMBER))
        self.assertEqual(context.exception.status_code, 403)

    def test_internal_endpoints_need_the_shared_token(self) -> None:
        require_internal_token(TEST_AUTH_ENVIRONMENT["INTERNAL_SERVICE_TOKEN"])
        for value in (None, "wrong-token"):
            with self.assertRaises(HTTPException) as context:
                require_internal_token(value)
            self.assertEqual(context.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
