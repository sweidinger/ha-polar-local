"""Petlibro Polar (PLAF109) MQTT protocol helpers.

Pure functions without Home Assistant dependencies, so they can be unit tested.
Protocol reverse engineered from captures of the Petlibro cloud talking to
firmware 3.0.14 and from strings in firmware 3.0.18 (see docs/API.md).
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any

MODEL = "PLAF109"
MANUAL_PLAN_ID = 666666666

# Events the cloud confirms on event/sub (everything else only gets a PUBACK).
EVENT_ECHO = {
    "DEVICE_START_EVENT",
    "ATTR_PUSH_EVENT",
    "GET_FEEDING_PLAN_EVENT",
    "WET_GRAIN_OUTPUT_EVENT",
}

PLATES = (1, 2, 3)


def base_topic(serial: str) -> str:
    """Return the topic root of one device."""
    return f"dl/{MODEL}/{serial}/device"


def now_ms() -> int:
    """Current time in milliseconds."""
    return int(time.time() * 1000)


def new_id() -> str:
    """Random message/link id like the cloud uses."""
    return uuid.uuid4().hex


def _offset(dt: datetime, tz: tzinfo) -> int:
    return int(dt.astimezone(tz).utcoffset().total_seconds())


def dst_transitions(tz: tzinfo, start: datetime | None = None,
                    count: int = 2) -> list[tuple[int, int]]:
    """Return the next ``count`` UTC-offset changes as (epoch ms, new offset s)."""
    now = start or datetime.now(timezone.utc)
    cur = prev = _offset(now, tz)
    result: list[tuple[int, int]] = []
    t = now
    for _ in range(400 * 24):
        t = t + timedelta(hours=1)
        off = _offset(t, tz)
        if off != prev:
            lo = t - timedelta(hours=1)
            while (t - lo) > timedelta(minutes=1):
                mid = lo + (t - lo) / 2
                if _offset(mid, tz) == prev:
                    lo = mid
                else:
                    t = mid
            edge = t.replace(second=0, microsecond=0)
            result.append((int(edge.timestamp() * 1000), off))
            prev = off
            if len(result) == count:
                break
    while len(result) < count:
        result.append((0, cur))
    return result


def ntp_reply(msg_id: str, tz: tzinfo, now: datetime | None = None) -> dict[str, Any]:
    """Answer to the device's NTP request (topic ntp/sub).

    ``code`` must not be 2030: firmware 3.0.18 unbinds itself on that code.
    """
    now = now or datetime.now(timezone.utc)
    cur = _offset(now, tz)
    trans = dst_transitions(tz, now)
    return {
        "cmd": "NTP",
        "ts": int(now.timestamp() * 1000),
        "msgId": msg_id,
        "code": 0,
        "calibrationTag": True,
        "timezoneOffsetSeconds": cur,
        "nextDSTOffsetSeconds": trans[0][1],
        "nextDSTTransitionTs": trans[0][0],
        "secondNextDSTOffsetSeconds": trans[1][1],
        "secondNextDSTTransitionTs": trans[1][0],
        "timezone": int(cur / 3600) if cur % 3600 == 0 else cur / 3600,
        "linkId": new_id(),
    }


def event_echo(data: dict[str, Any]) -> dict[str, Any] | None:
    """Confirmation the cloud sends for an event/post, or None."""
    cmd = data.get("cmd")
    if cmd not in EVENT_ECHO or "linkId" in data:
        return None
    echo = {"cmd": cmd, "ts": now_ms(), "msgId": data.get("msgId", ""),
            "code": 0, "linkId": new_id()}
    if cmd == "WET_GRAIN_OUTPUT_EVENT":
        echo.pop("msgId")
        echo["execStep"] = data.get("execStep", "")
    return echo


def service(cmd: str, **fields: Any) -> dict[str, Any]:
    """Build a service/sub command."""
    return {"cmd": cmd, "msgId": new_id(), "linkId": new_id(), "ts": now_ms(), **fields}


def plan_entry(plate: int, when: datetime, duration: int,
               plan_id: int | None = None, need_thaw: bool | None = None) -> dict[str, Any]:
    """One feeding plan. ``when`` is aware; the device expects UTC HH:MM."""
    if plate not in PLATES:
        raise ValueError(f"plate must be 1..3, got {plate}")
    if not 1 <= duration <= 240:
        raise ValueError(f"duration must be 1..240 minutes, got {duration}")
    utc = when.astimezone(timezone.utc)
    entry: dict[str, Any] = {
        "planId": plan_id if plan_id is not None
        else 70000000 + int(when.timestamp()) % 10000000 + plate,
        "executionTime": utc.strftime("%H:%M"),
        "executionDay": utc.strftime("%Y-%m-%d"),
        "plate": plate,
        "feedingDuration": duration,
    }
    if need_thaw is not None:
        entry["needThaw"] = need_thaw
    return entry


def feed_now_plan(plate: int, duration: int, local_now: datetime) -> dict[str, Any]:
    """Plan that opens immediately (how the Petlibro app opens the lid)."""
    return {
        "planId": MANUAL_PLAN_ID,
        "executionTime": local_now.strftime("%H:%M"),
        "executionDay": local_now.strftime("%Y-%m-%d"),
        "plate": plate,
        "feedingDuration": duration,
        "feedNowState": True,
    }


def binding_reply(msg_id: str) -> dict[str, Any]:
    """Confirmation for the device's BINDING request (topic system/sub)."""
    return {"cmd": "BINDING", "ts": now_ms(), "msgId": msg_id, "code": 0, "linkId": new_id()}


COOL_TARGET_MIN = 2.0
COOL_TARGET_MAX = 20.0


def snap_cool_target(celsius: float) -> float:
    """Round to the 0.5 C steps the patched firmware uses."""
    value = round(float(celsius) * 2) / 2
    if not COOL_TARGET_MIN <= value <= COOL_TARGET_MAX:
        raise ValueError(f"cooling target must be {COOL_TARGET_MIN}..{COOL_TARGET_MAX} C, got {celsius}")
    return value


def cool_target_fields(celsius: float) -> dict[str, Any]:
    """ATTR_SET fields for the set point of the patched firmware (>= 3.0.20).

    The firmware keeps the set point in the otherwise unused ``coolTimes``
    (tenths of a degree). It only stores ``coolTimes`` together with both
    time fields, so they are sent as well.
    """
    return {"coolStartTimeUtc": "00:00", "coolEndTimeUtc": "00:00",
            "coolTimes": int(round(snap_cool_target(celsius) * 10))}


# DEVICE_RESUME_SERVICE "event" values (firmware 3.0.18, UI handler 0x4200FDDC).
RESUME_EVENTS = {
    "anti_pinch": "CAT_ANTI_PINCH",
    "power_off": "POWER_OFF_OVER_8H",
    "door_motor": "BIN_DOOR_MOTOR_STALLED",
    "plate_motor": "DEVICE_CANNOT_ROTATE_EVENT",
    "cooling": "SNOWFLAKE_ERROR_EVENT",
}

# WET_GRAIN_MULTI_EVENT codes: fault -> codes that raise it / codes that clear it.
# Taken from the firmware's call sites (3.0.18) and their log texts.
FAULTS = {
    "cooling": ({1018}, {1031}),
    "probe": ({1015}, {1030}),
    "door_motor": ({1026, 1013}, {1011, 1022}),
    "plate_motor": ({1004, 1017}, {1020}),
    "power_off": ({1001}, {1023, 1024}),
    "battery": ({1025}, {1023, 1024}),
    "ir_sensor": ({1000, 1014, 1028}, {1029}),
}
# Fault that each DEVICE_RESUME event clears.
RESUME_CLEARS = {"anti_pinch": None, "power_off": "power_off", "door_motor": "door_motor",
                 "plate_motor": "plate_motor", "cooling": "cooling"}

EVENT_CODES = {
    1000: "Teller-Lichtschranke gestört", 1001: "Strom länger als 8 h ausgefallen",
    1002: "Plan konnte nicht gespeichert werden", 1003: "Klappe klemmt, Plan beendet",
    1004: "Tellermotor blockiert", 1005: "Plan-Speicherfehler", 1006: "Plan-Speicherfehler",
    1007: "Katze zu lange am Napf, Klappe zwangsweise zu",
    1008: "Plan beendet, Katze noch am Napf – Schließen verschoben",
    1009: "Katze weg, verschobener Plan beendet", 1011: "Klappe geschlossen",
    1013: "Klappenmotor-Fehler (zu wenig Strom)", 1014: "Klappen-Lichtschranke gestört",
    1015: "Temperaturfühler gestört", 1017: "Tellermotor-Fehler (zu wenig Strom)",
    1018: "Kühlung gestört", 1020: "Tellermotor wieder frei", 1021: "Kühl-Ereignis",
    1022: "Klappe frei", 1023: "Strom wieder da (Ausfall über 8 h)",
    1024: "Strom wieder da (Ausfall unter 8 h)", 1025: "Akkubetrieb",
    1026: "Klappenmotor blockiert", 1027: "Klappe klemmt beim Plan",
    1028: "IR-Sensor dauerhaft ausgelöst", 1029: "IR-Störung behoben (Katze weg)",
    1030: "Temperaturfühler wieder in Ordnung", 1031: "Kühlung wieder in Ordnung",
}

# Settings with an optional time window. AgingType 1 = always, 2 = only inside the window
# (start inclusive, end exclusive, may wrap midnight); times are UTC "HH:MM".
WINDOWS = {
    "light": ("lightSwitch", "lightAgingType", "lightingStartTimeUtc", "lightingEndTimeUtc",
              "lightingTimes"),
    "sound": ("soundSwitch", "soundAgingType", "soundStartTimeUtc", "soundEndTimeUtc",
              "soundTimes"),
}
AGING_ALWAYS = 1
AGING_WINDOW = 2


def local_to_utc_hhmm(value, tz: tzinfo, day: datetime | None = None) -> str:
    """Local wall-clock time -> device UTC 'HH:MM' (for today's offset)."""
    day = (day or datetime.now(tz)).astimezone(tz)
    local = day.replace(hour=value.hour, minute=value.minute, second=0, microsecond=0)
    return local.astimezone(timezone.utc).strftime("%H:%M")


def utc_hhmm_to_local(text: str | None, tz: tzinfo, day: datetime | None = None):
    """Device UTC 'HH:MM' -> local datetime.time, or None."""
    if not text or ":" not in str(text):
        return None
    try:
        hour, minute = (int(x) for x in str(text).split(":")[:2])
    except ValueError:
        return None
    day = (day or datetime.now(timezone.utc)).astimezone(timezone.utc)
    utc = day.replace(hour=hour % 24, minute=minute % 60, second=0, microsecond=0)
    return utc.astimezone(tz).time().replace(tzinfo=None)


def window_minutes(start: str, end: str) -> int:
    """Length of a UTC window in minutes (wraps midnight)."""
    sh, sm = (int(x) for x in start.split(":"))
    eh, em = (int(x) for x in end.split(":"))
    return ((eh * 60 + em) - (sh * 60 + sm)) % 1440


def wifi_change_fields(ssid: str, psk: str) -> dict[str, Any]:
    """Fields of WIFI_CHANGE_SERVICE (the firmware calls the key ``password``)."""
    return {"wifiSsid": ssid, "password": psk}
