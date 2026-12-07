"""Constants used only by the booking service (moved from the Part 1 monolith)."""

# Every event booking publishes goes to this Redis stream (notification reads it).
BOOKING_EVENT_STREAM = "events:booking"
# Members who miss this many booked sessions in the window cannot book again until
# the oldest no-show falls outside the window.
NO_SHOW_PENALTY_LIMIT = 3
NO_SHOW_PENALTY_DAYS = 30
# A place released by a cancellation, expired offer or no-show is held for the next
# member on the waiting list for this long. A class or personal training offer also
# ends at the session start; a pool offer ends this many minutes before the session ends.
WAITLIST_OFFER_MINUTES = 30
POOL_OFFER_CUTOFF_MINUTES = 15
# A confirmed booking not checked in this long after the start (or after it was made,
# for a booking made late) is a no-show.
CHECK_IN_GRACE_MINUTES = 10
# Check-in to a booked session opens this many minutes before the session starts.
CHECK_IN_OPENS_MINUTES = 15
# A member may book this many slots of one equipment type (e.g. squat racks) per day.
MAX_EQUIPMENT_SLOTS_PER_TYPE_PER_DAY = 2
EQUIPMENT_SLOT_CAPACITY = 1
# How often the scheduler expires offers and looks for no-shows.
BOOKING_JOBS_INTERVAL_SECONDS = 60
