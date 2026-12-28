# zwave-alarm-client

Async Python client (aiohttp) for the REST API of the [Z-Wave Alarm service](https://github.com/judeibe/zwave_alarm). Used by the [Home Assistant integration](https://github.com/judeibe/ha-zwave-alarm); contains no Home Assistant code.

```python
import aiohttp
from zwave_alarm_client import async_get_panel_state, async_stream_events, InvalidAuth, CannotConnect

async with aiohttp.ClientSession() as session:
    panel = await async_get_panel_state(session, "192.168.1.50", 3000, None)

    async for event in async_stream_events(session, "192.168.1.50", 3000, None):
        ...  # first event is a full `snapshot`, then `panel.changed`, `sensor.changed`, ...
```

Every call takes `(session, host, port, token, ...)`; `token` is optional: pass `None` (no `Authorization` header is sent, so only host and port are needed); a non-empty value is sent as a bearer token. A cookie session from `async_login` also works with `None`. Pass `secure=True` for https/wss.

## Coverage

| Area | Calls |
|---|---|
| Auth | `async_login`, `async_logout` |
| Panel | `async_get_panel_state`, `async_validate_connection`, `async_arm` (`bypass=`, `source=`; `NeedsBypass` carries `faulted`), `async_disarm` (zone-restricted guests return a panel with `disarmedZoneIds`) |
| Zones & sensors | `async_get_zones`, `async_create_zone`, `async_update_zone`, `async_delete_zone` (`force=`), `async_list_discoverable_sensors` (supported nodes only), `async_list_supported_devices` (the Ring allowlist), `async_quick_exit` (service 3.10: 5 s window, armed Home only), `async_get_sensors`, `async_get_sensor`, `async_assign_sensor`, `async_update_sensor` (also `placement`, `alertsOnly`, `armed={home, away}`, `chirpTone`; service 3.9 adds per-sensor `chimeEnabled`, `chimeSound`, `sensorKind` door/window/interior, `entryway`, `isInterior`, `quickExitEnabled` (`quickEntrySupported` is its deprecated alias); assign takes them as snake_case arguments), `async_unassign_sensor` |
| Users | `async_list_users` (`ha_person_id=` filter), `async_create_user` (`code` optional; guest expiry / `guest_zone_id`, `ha_person_id`, `ha_user_id`), `async_update_user`, `async_delete_user` |
| Codes (write-only) | `async_set_user_code(confirm_code=)` and `async_clear_user_code` return the per-lock `lockSync` list (codes are pushed to every enrolled lock; empty on services before 3.7), `async_set_duress_code`, `async_delete_duress_code`; users expose only `hasCode` and `hasDuressCode`. Codes are exactly 4 digits and unique (`CodeInUse`), at most 256 per location (`CodeLimit`). Role `installer` expires 48 h after creation. |
| Guest schedules | `async_get_guest_schedules`, `async_create_guest_schedule(user_id, name, days, all_day=, start=, end=, time_zone=)`, `async_update_guest_schedule(user_id, schedule_id, **fields)`, `async_delete_guest_schedule`. Keypad only (locks do not enforce them); an `end` at or before `start` is overnight. |
| Lockout policy | `async_get_lockout_policy`, `async_update_lockout_policy` |
| Modes | `async_get_modes`, `async_update_modes` (per-mode entry/exit delay, 0-180 s, default 60 s, and `chirpsEnabled` per mode including `disarmed`; administrator to change) |
| Alarm events | `async_panic(type, service=)` (PANIC, FIRE, MEDICAL, SOS), `async_silence`, `async_get_alarm_events(active=, limit=)`; `alarm.event` stream message |
| Sirens | `async_get_sirens`, `async_put_siren(node_id, kind, name=, duration_sec=)` (OUTDOOR 60-600 s, others fixed 600 s), `async_delete_siren`; `siren.changed` / `siren.removed` stream messages |
| Events | `async_get_events` (filters `type` (str or list), `device_id`, `user_id`, `since`, `until`, `before`, `limit` 1-500; events carry `actor`, `deviceId`, `deviceName`; `keypad_code_rejected` events also carry `keypadNodeId`, `attemptCount` and `lastAttemptAt`, `None` on other types) |
| Mode schedules | `async_get_mode_schedules`, `async_create_mode_schedule`, `async_update_mode_schedule(schedule_id, **fields)`, `async_delete_mode_schedule`; a clash is `ScheduleConflict` (`conflicts_with`); `mode-schedule.changed` / `.removed` stream messages |
| HA links | `async_create_ha_link`, `async_delete_ha_link` |
| Keypads | `async_list_keypads`, `async_chime_keypad`, `async_get_keypad_settings`, `async_update_keypad_settings` (`requireCodeToArm`, `volume` 0-99; administrator to change); `keypad.event` stream message (`input.kind` `code_rejected` carries `attempts`, see below) |
| Schlage locks | `async_list_locks`, `async_get_lock`, `async_refresh_lock`, `async_update_lock_settings`, `async_list_lock_users`, `async_set_lock_user_code`, `async_clear_lock_user_code`, `async_get_lock_schedule_slots`, `async_set_lock_schedules_enabled`, `async_get_lock_schedule`, `async_set_lock_schedule`, `async_clear_lock_schedule`, `async_list_discoverable_locks`, `async_enroll_lock`, `async_unenroll_lock`, `async_set_locked`, `async_get_lock_mode_settings`, `async_put_lock_mode_settings` (arm on lock with a code or one touch, disarm on unlock, per-mode lock/unlock actions; all off by default; `lock.event` stream message); `lock_capabilities`, `lock_supports_schedule`, `validate_lock_code` (see below) |
| Push channel | `async_stream_events` (sends keepalive pings, drops `pong`s; reconnect policy is the caller's) |

### Arming with faulted sensors

An open or offline intrusion sensor armed for the target mode makes `async_arm` raise `NeedsBypass` (service `409 needs_bypass`); nothing changed. Confirm by retrying with their ids:

```python
try:
    await async_arm(session, host, port, token, "armed_away", source="app")
except NeedsBypass as err:
    await async_arm(session, host, port, token, "armed_away", [f["sensorId"] for f in err.faulted], "app")
```

`source` is `app`, `keypad`, `lock`, `schedule` or `alexa`; `lock` and `schedule` bypass automatically. `Panel` gains `bypassedDeviceIds`, `exitEndsAt` and `entryEndsAt` (all optional against older services).

### Rejected keypad codes

A code the keypad refuses (unknown, locked account, expired guest code, guest outside their schedule, or a duress code used to arm) is recorded as a security event and streamed. A refusal with no code typed, or a wrong code typed while disarmed, is not. The client never sees the code, the user or the reason.

- **Stream.** `keypad.event` with `input = {"kind": "code_rejected", "attempts": n}` (`KeypadInput`). It arrives for every rejected code; `attempts` counts the keypad's current 60 s window, this one included (a burst of three gives 1, 2, 3, then 1 again in the next window). Read `attempts` from here for a live count. `event.recorded` is pushed once per window, with its usual shape and no count.
- **History.** `async_get_events(type="keypad_code_rejected")` returns one `SecurityEvent` per keypad per window: `occurredAt` is the window start, `keypadNodeId` the keypad's node, `attemptCount` the rejected codes (at least 1) and `lastAttemptAt` the latest (epoch ms). `source` is `system`, `actor` is `System`, `sourceUserId` is `None` and `deviceId` is `node-<n>`. All three new fields are `None` on every other event type and absent on an older service.
- **Compatibility.** Unknown `input.kind` values and unknown event `type` values still parse: ignore the ones you do not handle.

### Schlage locks (BE469 / BE468)

Follows the service's `contracts/locks.md`. Under `/api/v1`; `userId` is 1-30; no endpoint returns a stored code.

| Call | Request |
|---|---|
| `async_list_locks` / `async_get_lock` | `GET /locks` (`{locks}`), `GET /locks/{nodeId}` |
| `async_refresh_lock` | `POST /locks/{nodeId}/refresh`: re-read every parameter and the schedule slot counts |
| `async_update_lock_settings` | `PATCH /locks/{nodeId}/settings`, any non-empty subset of `LockSettingsUpdate`, validated as a whole |
| `async_list_lock_users` | `GET /locks/{nodeId}/users` (`{users: [{userId, status}]}`, status `enabled`/`disabled`/`available`) |
| `async_set_lock_user_code` / `async_clear_lock_user_code` | `PUT` (`{code, status?}`) / `DELETE /locks/{nodeId}/users/{userId}/code` |
| `async_get_lock_schedule_slots` | `GET /locks/{nodeId}/schedules` (`{slots}`) |
| `async_set_lock_schedules_enabled` | `PUT /locks/{nodeId}/users/{userId}/schedules/enabled` with `{enabled}` |
| `async_get_lock_schedule` / `async_set_lock_schedule` / `async_clear_lock_schedule` | `GET` / `PUT` / `DELETE /locks/{nodeId}/users/{userId}/schedules/{weekDay\|yearDay\|dailyRepeating}/{slotId}` |

Create entities from a lock's `supportedSettings`. Any value in `settings` / `diagnostics` is `None` until the lock reports it; BE469-only settings are always `None` on a BE468 and writing one is a `BadRequest`. Failures to reach the lock (`502 lock_unavailable`) raise `LockUnavailable`, a `CannotConnect`.

| Setting | Param | Notes |
|---|---|---|
| `beeper`, `vacationMode`, `lockAndLeave`, `autoLock` | 0x03, 0x04, 0x05, 0x0F | bool (wire 0x00 / 0xFF) |
| `pinLength` | 0x10 | 4-8, default 4; does not rewrite existing codes |
| `alarmMode` | 0x07 | `off`, `alert`, `tamper`, `forced_entry`; BE469 only |
| `alertSensitivity`, `tamperSensitivity`, `kickSensitivity` | 0x08-0x0A | 0 (unsupported), 1 (most), 3 (medium), 5 (least); 2 and 4 undocumented; BE469 only |
| `localControls` | 0x0B | `True` = local control enabled; BE469 only |

Read-only `diagnostics`: `electronicTransitionCount` (0x0C), `mechanicalTransitionCount` (0x0D), `electronicFailedCount` (0x0E), `electronicHighPreloadTransitionCount` (0x11), `bootloaderVersion` (0x12), `userSlotBitField` (0x06, 4 bytes) and `occupiedUserSlots` (that field decoded to slots 1-30). `scheduleSlots` and `userSlotCount` give the per-user schedule slots per kind and the number of user slots.

Schedules: weekdays are numbers 0 (Sunday) to 6 (Saturday); `yearDay` years are two digits (26 = 2026); `dailyRepeating` takes `weekdays`, a start and a duration.

Codes must be 4-8 digits: `async_set_lock_user_code` and `validate_lock_code` raise `BadRequest` locally otherwise, and passing the lock's `settings["pinLength"]` as `pin_length=` requires that exact length. `async_update_lock_settings` checks `pinLength` (4-8) and sensitivities (0-5) before sending.

The stream carries `lock.changed` (`{lock: LockSummary}`) and the snapshot gains `locks`; see `LockChanged`.

**Enrollment.** A lock is only *paired* until an administrator enrolls it. `GET /locks`, the snapshot's `locks` and `lock.changed` carry enrolled locks only, so every `LockSummary` you receive is enrolled (there is no `enrolled` field): create a device from it, and remove the device on `lock.removed` (`{nodeId}`, `LockRemoved`; sent on unenroll and when the node leaves the network). `async_list_discoverable_locks` (`GET /locks/available`, administrators) returns `AvailableLock` (`nodeId`, `model`, `label`, `connectivityStatus`, `secure`) to choose from; never build devices from it. `async_enroll_lock` (`PUT /locks/{nodeId}/enrollment`, returns the `LockSummary`) and `async_unenroll_lock` (`DELETE`) are idempotent and administrator-only. Unenrolling first clears the lock's user codes and schedules, then always unenrolls, and returns `UnenrollResult` (`{nodeId, cleared, failures}`): when `cleared` is `False` (e.g. the lock was unreachable) its codes may still work, so tell the user to clear them at the lock; enrolling a lock included without S0/S2 raises `LockNotSecure` (a `Conflict`, `409 lock_not_secure`): exclude and re-include it securely.

**Lock and unlock.** `LockSummary.locked` is `True` (bolt thrown), `False` (retracted) or `None` (not reported); it also follows keypad, thumb-turn and auto-lock events. `async_set_locked(node_id, locked)` (`PUT /locks/{nodeId}/state`) returns the `LockSummary` as it was when the lock answered, which may still show the old state: wait for `lock.changed`. `502 lock_unavailable` -> `LockUnavailable`.

**Capabilities.** `lock_capabilities(lock)` returns `LockCapabilities`: `secure` (`bool | None`), `userCodes`, `alarmSettings`, `schedules` (`weekDay` / `yearDay` / `dailyRepeating`, each `True`, `False` or `None` = not reported yet) and `userSlots` (from `userSlotCount`). Hide anything `False`; treat `None` as unknown and refresh. `lock_supports_schedule(lock, kind)` is the shortcut. Reading or writing a kind with no slots is `400 schedule_kind_unsupported`, raised as `ScheduleKindUnsupported` (a `BadRequest`). Only for an older service with no `capabilities` are the flags derived from `scheduleSlots` (0 slots = `False`) and `supportedSettings`.

Response shapes are available as `TypedDict`s in `zwave_alarm_client.models`.

## Errors

All derive from `ZwaveAlarmError`: `CannotConnect` (unreachable, timeout, 5xx; `ServiceUnavailable` for 503), `InvalidAuth` (401), `Forbidden` (403), `NotFound` (404), `BadRequest` (400, message names the field), `Conflict` (409; `CommandRejected` for a lost arm/disarm race, `ZoneNotEmpty`, `ZoneInUse`, `CodeInUse`, `CodeLimit`, `NeedsBypass` (`.faulted`), `ScheduleConflict` (`.conflicts_with`)), `UnsupportedDevice` (422 `unsupported_device`: the node is not a Ring-supported sensor), `CategoryMismatch` (422 `category_mismatch`), `QuickExitDisabled` (409 `quick_exit_disabled`) and `QuickExitUnavailable` (409 `quick_exit_unavailable`: panel not armed Home, or the sensor is open, tampered or offline), both `Conflict`s, `AccountLocked` (423), `TooManyRequests` (429 `too_many_requests` on login or on `async_disarm` after 10 failed attempts per IP per minute; `.retry_after` is the `Retry-After` seconds, or `None` if the header is missing or not whole seconds), `ScheduleKindUnsupported` (400 `schedule_kind_unsupported`, a `BadRequest`), `LockNotSecure` (409 `lock_not_secure`, a `Conflict`), `LockUnavailable` (502 `lock_unavailable`, a `CannotConnect`).

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e '.[test]'
pytest
```

Commits follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/): `fix` releases a patch, `feat` a minor, `BREAKING CHANGE`/`!` a major. Releases are tagged and published to PyPI from `main`.
