"""Test stand-ins for the parts of booking that talk to other services."""

from dataclasses import replace
from uuid import UUID, uuid4

from shared.snapshots import MembershipSnapshot


class FakeMemberships:
    """Stands in for MembershipReader: memberships kept in a dict instead of Redis.

    The real reader reads the membership service's Redis snapshot; booking only ever calls
    current(user_id), so that is all the fake needs.
    """

    def __init__(self) -> None:
        self.by_user: dict[UUID, MembershipSnapshot] = {}

    def add(self, member: MembershipSnapshot) -> UUID:
        """Give the member a new id, store their membership and return the id."""
        user_id = uuid4()
        self.by_user[user_id] = replace(member, user_id=user_id)
        return user_id

    def change(self, user_id: UUID, **changes: object) -> None:
        """Change a member's membership, as a new snapshot from membership would."""
        self.by_user[user_id] = replace(self.by_user[user_id], **changes)

    async def current(self, user_id: UUID) -> MembershipSnapshot | None:
        return self.by_user.get(user_id)
