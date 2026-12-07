"""Constants used only by the access service (moved from the Part 1 monolith)."""

from enum import Enum


class CacheKey(Enum):
    # Visits per zone, kept for a day after the last entry.
    OCCUPANCY = ("zone-visits", 24 * 60 * 60)
    VIP_WAITLIST = ("vip-waitlist", 24 * 60 * 60)
    # When each member on a VIP waiting list last scanned (keeps their place while they return).
    VIP_WAITLIST_SEEN = ("vip-waitlist-seen", 24 * 60 * 60)

    @property
    def prefix(self) -> str:
        return self.value[0]

    @property
    def ttl_seconds(self) -> int:
        return self.value[1]

    def build(self, *parts: str) -> str:
        normalized_parts = (part.strip().lower() for part in parts if part.strip())
        return ":".join((self.prefix, *normalized_parts))


# How long a visit counts towards a zone's occupancy before the member is treated as gone.
ZONE_STAY_MINUTES = {
    "gym_floor": 180,
    "vip_sauna": 30,
    "vip_massage": 60,
    "vip_cold_plunge": 15,
}
VIP_ROOM_CAPACITY = 8
# A member who does not come back within this time loses their place on a VIP waiting list.
VIP_WAITLIST_HOLD_MINUTES = 30
SECONDS_PER_MINUTE = 60
VIP_WAITLIST_HOLD_SECONDS = VIP_WAITLIST_HOLD_MINUTES * SECONDS_PER_MINUTE
