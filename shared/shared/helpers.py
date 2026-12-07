from datetime import UTC, date, datetime


def normalize_email(email: str) -> str:
    return email.strip().casefold()


def utc_now() -> datetime:
    """The current time as a timezone-aware UTC datetime. Use it for every stored timestamp."""
    return datetime.now(UTC)


def utc_today() -> date:
    """Today's date in UTC. Membership dates and booking days are compared against this."""
    return utc_now().date()
