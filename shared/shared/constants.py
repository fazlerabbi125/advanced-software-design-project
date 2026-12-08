"""Constants used by every service. Service-specific values live in each service's own
``app/shared/constants.py``."""

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
HEALTH_CHECK_TIMEOUT_SECONDS = 5

# Header that other services send when calling a service's /internal endpoints.
INTERNAL_TOKEN_HEADER = "X-Internal-Token"

# Each producer keeps roughly this many recent events in its Redis stream.
EVENT_STREAM_MAXLEN = 10_000
# A message whose handler keeps failing is moved to the dead-letter stream after this
# many deliveries, so one bad event cannot block a consumer forever.
EVENT_MAX_DELIVERIES = 5
EVENT_DEAD_LETTER_STREAM = "events:dead"
# Kept short so a blocking read never outlasts the Redis client's socket timeout.
EVENT_READ_BLOCK_MS = 2_000
EVENT_READ_BATCH = 50
# Pause before re-reading pending messages after a handler fails: starts at the base, doubles
# with each delivery (with jitter) and never exceeds the maximum.
EVENT_RETRY_BASE_SECONDS = 1.0
EVENT_RETRY_MAX_SECONDS = 30.0
# Pause before restarting a consumer loop that crashed.
EVENT_CONSUMER_RESTART_SECONDS = 2.0

# Optimistic Redis transactions (WATCH/MULTI/EXEC) retry this many times when another
# client changes the watched key between WATCH and EXEC.
SNAPSHOT_WRITE_RETRIES = 5
INTERNAL_HTTP_TIMEOUT_SECONDS = 2.0
