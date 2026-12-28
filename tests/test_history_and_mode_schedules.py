"""Phase 5: event filters and fields, and mode schedules."""

from __future__ import annotations

import aiohttp
import pytest
from aioresponses import aioresponses
from yarl import URL

import zwave_alarm_client as api

HOST = "192.168.1.50"
PORT = 3000
BASE = f"http://{HOST}:{PORT}/api/v1"
SCHEDULE = {
    "id": "m1", "name": "Night", "mode": "armed_home", "time": "22:00", "days": ["mon", "tue"],
    "enabled": True, "timeZone": "America/Chicago", "createdAt": 1, "lastRunAt": None,
}


async def _call(fn, *args, **kwargs):
    async with aiohttp.ClientSession() as session:
        return await fn(session, HOST, PORT, None, *args, **kwargs)


def _err(code: str, **extra) -> dict:
    return {"error": {"code": code, "message": code, **extra}}


async def test_events_filters_are_sent_only_when_given_and_type_list_is_joined() -> None:
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/events", payload=[])
        mocked.get(
            f"{BASE}/events?before=e9&deviceId=s1&limit=500&since=1&type=tamper%2Ctamper_cleared&until=2&userId=u1",
            payload=[{"id": "e1", "actor": "Alex", "deviceId": "s1", "deviceName": "Door"}],
        )
        assert await _call(api.async_get_events) == []
        events = await _call(
            api.async_get_events, since=1, until=2, limit=500, type=["tamper", "tamper_cleared"],
            device_id="s1", user_id="u1", before="e9",
        )
    assert events[0]["deviceName"] == "Door"


async def test_events_single_type_string_and_bad_request() -> None:
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/events?type=armed", payload=[])
        mocked.get(f"{BASE}/events?type=nope", status=400, payload=_err("bad_request"))
        assert await _call(api.async_get_events, type="armed") == []
        with pytest.raises(api.BadRequest):
            await _call(api.async_get_events, type="nope")


async def test_mode_schedule_crud() -> None:
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/mode-schedules", payload=[SCHEDULE])
        mocked.post(f"{BASE}/mode-schedules", status=201, payload=SCHEDULE)
        mocked.post(f"{BASE}/mode-schedules", status=201, payload=SCHEDULE)
        mocked.patch(f"{BASE}/mode-schedules/m1", payload=SCHEDULE)
        mocked.delete(f"{BASE}/mode-schedules/m1", status=204)
        assert await _call(api.async_get_mode_schedules) == [SCHEDULE]
        await _call(api.async_create_mode_schedule, "Night", "armed_home", "22:00", ["mon"])
        await _call(
            api.async_create_mode_schedule, "Night", "armed_home", "22:00", ["mon"], False, "America/Chicago"
        )
        await _call(api.async_update_mode_schedule, "m1", enabled=False, time_zone=None)
        assert await _call(api.async_delete_mode_schedule, "m1") is None
        plain, full = mocked.requests[("POST", URL(f"{BASE}/mode-schedules"))]
        (patch,) = mocked.requests[("PATCH", URL(f"{BASE}/mode-schedules/m1"))]
    assert plain.kwargs["json"] == {"name": "Night", "mode": "armed_home", "time": "22:00", "days": ["mon"]}
    assert full.kwargs["json"]["enabled"] is False and full.kwargs["json"]["timeZone"] == "America/Chicago"
    assert patch.kwargs["json"] == {"enabled": False, "timeZone": None}


async def test_schedule_conflict_exposes_conflicting_id() -> None:
    with aioresponses() as mocked:
        mocked.post(f"{BASE}/mode-schedules", status=409, payload=_err("schedule_conflict", conflictsWith="m7"))
        with pytest.raises(api.ScheduleConflict) as info:
            await _call(api.async_create_mode_schedule, "Dup", "armed_away", "22:00", ["mon"])
    assert info.value.conflicts_with == "m7"
    assert isinstance(info.value, api.Conflict)


async def test_mode_schedule_errors_and_unknown_field() -> None:
    with aioresponses() as mocked:
        mocked.delete(f"{BASE}/mode-schedules/nope", status=404, payload=_err("not_found"))
        with pytest.raises(api.NotFound):
            await _call(api.async_delete_mode_schedule, "nope")
    with pytest.raises(TypeError):
        await _call(api.async_update_mode_schedule, "m1", colour="red")


REJECTED = {
    "id": "e7", "type": "keypad_code_rejected", "source": "system", "sourceUserId": None, "relatedZoneId": None,
    "relatedSensorId": None, "details": "Code rejected at keypad (3 attempts)", "occurredAt": 1_700_000_000_000,
    "actor": "System", "deviceId": "node-12", "deviceName": "Ring Keypad",
    "keypadNodeId": 12, "attemptCount": 3, "lastAttemptAt": 1_700_000_042_000,
}
ARMED = {
    "id": "e8", "type": "armed", "source": "app", "sourceUserId": "u1", "relatedZoneId": None, "relatedSensorId": None,
    "details": None, "occurredAt": 1_700_000_100_000, "actor": "Alex", "deviceId": None, "deviceName": None,
    "keypadNodeId": None, "attemptCount": None, "lastAttemptAt": None,
}


def test_keypad_code_rejected_is_a_security_event_type() -> None:
    assert "keypad_code_rejected" in api.SecurityEventType.__args__


async def test_rejected_code_events_filter_by_type_and_keep_the_new_fields() -> None:
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/events?type=keypad_code_rejected", payload=[REJECTED])
        mocked.get(f"{BASE}/events?type=armed%2Ckeypad_code_rejected", payload=[ARMED, REJECTED])
        only = await _call(api.async_get_events, type="keypad_code_rejected")
        mixed = await _call(api.async_get_events, type=["armed", "keypad_code_rejected"])
    assert only == [REJECTED]
    assert (only[0]["keypadNodeId"], only[0]["attemptCount"], only[0]["lastAttemptAt"]) == (12, 3, 1_700_000_042_000)
    assert only[0]["lastAttemptAt"] >= only[0]["occurredAt"]
    assert mixed == [ARMED, REJECTED]


async def test_new_event_fields_are_null_on_other_types_and_absent_on_older_services() -> None:
    older = {"id": "e1", "type": "armed", "source": "app", "sourceUserId": None, "relatedZoneId": None,
             "relatedSensorId": None, "details": None, "occurredAt": 1}
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/events", payload=[ARMED, older])
        events = await _call(api.async_get_events)
    assert events[0]["keypadNodeId"] is None and events[0]["attemptCount"] is None
    assert events[0]["lastAttemptAt"] is None
    assert not {"keypadNodeId", "attemptCount", "lastAttemptAt"} & set(events[1])


async def test_unknown_event_types_and_fields_still_parse() -> None:
    future = {**REJECTED, "id": "e9", "type": "from_the_future", "somethingNew": 1}
    with aioresponses() as mocked:
        mocked.get(f"{BASE}/events", payload=[future, REJECTED])
        events = await _call(api.async_get_events)
    assert events == [future, REJECTED]


def test_rejected_code_models_carry_no_code_field() -> None:
    forbidden = {"code", "pin", "enteredCode", "userId", "reason"}
    assert not forbidden & set(api.KeypadInput.__annotations__)
    assert not forbidden & set(api.SecurityEvent.__annotations__)
    assert {"keypadNodeId", "attemptCount", "lastAttemptAt"} <= set(api.SecurityEvent.__annotations__)
    assert "attempts" in api.KeypadInput.__annotations__
