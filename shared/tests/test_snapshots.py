import json
import unittest
from datetime import date, timedelta
from uuid import uuid4

import httpx

from shared.events import Event
from shared.helpers import utc_today
from shared.snapshots import (
    MembershipSnapshot,
    PlanSnapshot,
    get_membership,
    get_user_id_for_template,
    membership_key,
    plan_key,
    read_snapshot,
    write_snapshot,
)
from shared.testing import RedisTestCase

STREAM = "events:membership"
PLAN = {
    "plan_id": 3,
    "name": "Premium",
    "is_active": True,
    "booking_window_days": 7,
    "weekly_booking_limit": 10,
    "entitlements": ["gym_floor_access", "vip_area_access"],
}


def membership_data(user_id, **overrides) -> dict:
    today = utc_today()
    data = {
        "user_id": str(user_id),
        "membership_id": 1,
        "plan_id": 3,
        "status": "active",
        "starts_on": today.isoformat(),
        "ends_on": (today + timedelta(days=29)).isoformat(),
    }
    data.update(overrides)
    return data


class MembershipSnapshotTests(unittest.TestCase):
    def test_entitlement_needs_active_dates_and_plan(self) -> None:
        user_id = uuid4()
        snapshot = MembershipSnapshot.from_dict(
            membership_data(user_id), PlanSnapshot.from_dict(PLAN)
        )
        self.assertTrue(snapshot.has_entitlement("vip_area_access"))
        self.assertFalse(snapshot.has_entitlement("pool_booking"))
        self.assertFalse(snapshot.has_entitlement("vip_area_access", date(2000, 1, 1)))
        cancelled = MembershipSnapshot.from_dict(
            membership_data(user_id, status="cancelled"), PlanSnapshot.from_dict(PLAN)
        )
        self.assertFalse(cancelled.is_active_on())


class WriteSnapshotTests(RedisTestCase):
    async def test_newer_version_replaces_and_older_version_is_ignored(self) -> None:
        key = membership_key(uuid4())
        self.assertTrue(await write_snapshot(self.redis, key, 2, {"status": "active"}))
        self.assertFalse(await write_snapshot(self.redis, key, 1, {"status": "stale"}))
        self.assertEqual(await read_snapshot(self.redis, key), {"status": "active"})
        self.assertTrue(await write_snapshot(self.redis, key, 3, {"status": "cancelled"}))
        self.assertEqual(await read_snapshot(self.redis, key), {"status": "cancelled"})

    async def test_snapshot_and_event_are_written_together(self) -> None:
        key = membership_key(uuid4())
        event = Event(type="MembershipActivated", data={"membership_id": 1})
        await write_snapshot(self.redis, key, 1, {"status": "active"}, stream=STREAM, event=event)
        messages = await self.redis.xrange(STREAM)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0][1]["id"], event.id)

    async def test_event_is_still_published_when_snapshot_is_older(self) -> None:
        key = membership_key(uuid4())
        await write_snapshot(self.redis, key, 5, {"status": "active"})
        stored = await write_snapshot(
            self.redis, key, 4, {"status": "old"}, stream=STREAM, event=Event(type="X", data={})
        )
        self.assertFalse(stored)
        self.assertEqual(await self.redis.xlen(STREAM), 1)
        self.assertEqual(await read_snapshot(self.redis, key), {"status": "active"})

    async def test_write_is_retried_when_another_client_changes_the_key(self) -> None:
        key = membership_key(uuid4())
        interfering = True
        original_pipeline = self.redis.pipeline

        def pipeline_with_interference(*args, **kwargs):
            pipe = original_pipeline(*args, **kwargs)
            original_hget = pipe.hget

            async def hget(name, field):
                nonlocal interfering
                value = await original_hget(name, field)
                if interfering:
                    interfering = False
                    # Another writer lands between WATCH and EXEC: EXEC must fail and retry.
                    await self.redis.hset(key, mapping={"version": "1", "data": json.dumps({})})
                return value

            pipe.hget = hget
            return pipe

        self.redis.pipeline = pipeline_with_interference
        self.assertTrue(await write_snapshot(self.redis, key, 2, {"status": "active"}))
        self.assertEqual(await read_snapshot(self.redis, key), {"status": "active"})


class FallbackReadTests(RedisTestCase):
    async def test_missing_key_falls_back_to_the_owning_service(self) -> None:
        user_id = uuid4()
        calls: list[httpx.Request] = []

        def respond(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(200, json={"membership": membership_data(user_id), "plan": PLAN})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            snapshot = await get_membership(
                self.redis,
                http,
                user_id,
                membership_service_url="http://membership:8000",
                internal_token="secret",
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].headers["X-Internal-Token"], "secret")
        self.assertTrue(snapshot.has_entitlement("vip_area_access"))

    async def test_present_keys_are_read_without_http(self) -> None:
        user_id = uuid4()
        await write_snapshot(self.redis, membership_key(user_id), 1, membership_data(user_id))
        await write_snapshot(self.redis, plan_key(3), 1, PLAN)

        def fail(request: httpx.Request) -> httpx.Response:
            raise AssertionError("no HTTP call expected")

        async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as http:
            snapshot = await get_membership(
                self.redis, http, user_id, membership_service_url="http://x", internal_token="t"
            )
        self.assertEqual(snapshot.plan.name, "Premium")

    async def test_unknown_template_returns_none(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: httpx.Response(404))
        ) as http:
            user_id = await get_user_id_for_template(
                self.redis, http, uuid4(), identity_service_url="http://x", internal_token="t"
            )
        self.assertIsNone(user_id)


if __name__ == "__main__":
    unittest.main()
