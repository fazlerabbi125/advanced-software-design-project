"""Constants used only by the equipment service."""

# Every event equipment publishes goes to this Redis stream (booking reads it).
# The event types are in shared.events.EventType, the contract shared with booking's consumer.
EQUIPMENT_EVENT_STREAM = "events:equipment"
