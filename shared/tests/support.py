"""Fixed settings for the token tests."""

TEST_AUTH_ENVIRONMENT = {
    "JWT_ACCESS_SECRET_KEY": "test-only-access-secret-0123456789abcdef",
    "JWT_ISSUER": "test-issuer",
    "JWT_AUDIENCE": "test-audience",
    "INTERNAL_SERVICE_TOKEN": "test-internal-token",
}
