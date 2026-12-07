"""Constants used only by the notification service."""

# Consumer group this service reads every event stream with.
NOTIFICATION_CONSUMER_GROUP = "notification"
MEMBERSHIP_EVENT_STREAM = "events:membership"
BOOKING_EVENT_STREAM = "events:booking"
NOTIFICATION_SSE_POLL_SECONDS = 15.0
