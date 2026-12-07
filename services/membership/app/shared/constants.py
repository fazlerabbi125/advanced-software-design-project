"""Constants used only by the membership service."""

# Every event membership publishes goes to this Redis stream.
MEMBERSHIP_EVENT_STREAM = "events:membership"
# Upper limits for manager-configured plans. Larger values overflow date arithmetic in
# booking and renewal (e.g. now + timedelta(days=...)), or are clearly typos.
MAX_PLAN_PRICE_MINOR = 1_000_000  # EUR 10,000
MAX_PLAN_DURATION_DAYS = 3650
MAX_BOOKING_WINDOW_DAYS = 365
MAX_WEEKLY_BOOKING_LIMIT = 1000
