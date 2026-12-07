"""Constants used only by the equipment service."""

# Every event equipment publishes goes to this Redis stream (booking reads it).
EQUIPMENT_EVENT_STREAM = "events:equipment"

# Equipment's event types. The names and data keys are agreed with booking's consumer
# (services/booking/app/events.py); change both together.
UNIT_REGISTERED = "UnitRegistered"
FAULT_CONFIRMED = "FaultConfirmed"
UNIT_REPAIRED = "UnitRepaired"
