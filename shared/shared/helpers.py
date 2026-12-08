import random
from datetime import UTC, date, datetime


def normalize_email(email: str) -> str:
    return email.strip().casefold()


def utc_now() -> datetime:
    """The current time as a timezone-aware UTC datetime. Use it for every stored timestamp."""
    return datetime.now(UTC)


def utc_today() -> date:
    """Today's date in UTC. Membership dates and booking days are compared against this."""
    return utc_now().date()


def backoff_delay(attempt: int, base: float, cap: float) -> float:
    """Seconds to wait before retry ``attempt`` (1, 2, 3, ...).

    The delay doubles with each attempt up to ``cap``, then a random point in its upper half is
    picked ("equal jitter"), so clients recovering from the same outage do not retry together.
    """
    delay = min(cap, base * 2 ** (attempt - 1))
    return random.uniform(delay / 2, delay)
