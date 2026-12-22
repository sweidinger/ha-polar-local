"""Tests for the pure protocol helpers."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from custom_components.polar_local import protocol as p

BERLIN = ZoneInfo("Europe/Berlin")


def test_ntp_reply_matches_cloud_capture():
    # cloud answer captured on 2026-10-29 (CET, next switch 2027-03-28)
    now = datetime(2026, 10, 29, 13, 0, tzinfo=timezone.utc)
    r = p.ntp_reply("abc", BERLIN, now)
    assert r["code"] == 0 and r["msgId"] == "abc" and r["calibrationTag"] is True
    assert r["timezoneOffsetSeconds"] == 3600 and r["timezone"] == 1
    assert r["nextDSTOffsetSeconds"] == 7200
    assert r["nextDSTTransitionTs"] == 1806195600000
    assert r["secondNextDSTOffsetSeconds"] == 3600
    assert r["secondNextDSTTransitionTs"] == 1824944400000


def test_event_echo_rules():
    assert p.event_echo({"cmd": "HEARTBEAT"}) is None
    assert p.event_echo({"cmd": "ATTR_PUSH_EVENT", "linkId": "x"}) is None
    e = p.event_echo({"cmd": "DEVICE_START_EVENT", "msgId": "m1"})
    assert e["msgId"] == "m1" and e["code"] == 0
    w = p.event_echo({"cmd": "WET_GRAIN_OUTPUT_EVENT", "msgId": "m2", "execStep": "OPEN_DOOR"})
    assert "msgId" not in w and w["execStep"] == "OPEN_DOOR"


def test_plan_entry_is_utc():
    when = datetime(2026, 10, 30, 19, 0, tzinfo=BERLIN)
    e = p.plan_entry(3, when, 30)
    assert e["executionTime"] == "18:00" and e["executionDay"] == "2026-10-30"
    assert e["plate"] == 3 and e["feedingDuration"] == 30 and "needThaw" not in e
    assert p.plan_entry(1, when, 5, need_thaw=False)["needThaw"] is False


def test_plan_entry_validates():
    when = datetime(2026, 10, 30, 19, 0, tzinfo=BERLIN)
    with pytest.raises(ValueError):
        p.plan_entry(4, when, 5)
    with pytest.raises(ValueError):
        p.plan_entry(1, when, 0)


def test_binding_reply():
    r = p.binding_reply("AF05X1")
    assert r == {**r, "cmd": "BINDING", "msgId": "AF05X1", "code": 0}
    assert len(r["linkId"]) == 32


def test_cool_target_fields():
    assert p.cool_target_fields(11) == {"coolTarget": 11.0}
    assert p.cool_target_fields(7.74) == {"coolTarget": 7.5}
    assert p.snap_cool_target(2.0) == 2.0 and p.snap_cool_target(20) == 20.0
    for bad in (1.5, 20.5, -3):
        with pytest.raises(ValueError):
            p.cool_target_fields(bad)


def test_time_helpers():
    from datetime import time as dtime
    winter = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    summer = datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc)
    assert p.local_to_utc_hhmm(dtime(7, 30), BERLIN, winter) == "06:30"
    assert p.local_to_utc_hhmm(dtime(7, 30), BERLIN, summer) == "05:30"
    assert p.utc_hhmm_to_local("06:30", BERLIN, winter) == dtime(7, 30)
    assert p.utc_hhmm_to_local(None, BERLIN) is None
    assert p.window_minutes("22:00", "06:00") == 480
    assert p.window_minutes("06:00", "20:00") == 840


def test_fault_tables_consistent():
    for fault, (raise_codes, clear_codes) in p.FAULTS.items():
        assert not raise_codes & clear_codes
        for code in raise_codes | clear_codes:
            assert code in p.EVENT_CODES
    assert set(p.RESUME_CLEARS) == set(p.RESUME_EVENTS)


def test_ble_frames_and_answers():
    from custom_components.polar_local import protocol as p

    frame = p.ble_wifi_frame(7, "MeinWLAN", "x" * 9)
    assert frame[:6] == b"DL\x01\x01\x07\x13" and frame[-1] == 0xFF
    body = frame[4:6 + frame[5]]
    crc = p.crc16_modbus(body)
    assert frame[-3:-1] == bytes([crc & 0xFF, crc >> 8])
    assert p.crc16_modbus(b"123456789") == 0x4B37
    assert p.ble_broker_frame(2, "10.0.1.175", 1883, "4711")[6:] .startswith(b"\x0f10.0.1.175:1883\x044711")
    assert p.ble_parse_answer(bytes.fromhex("444c0100090100ff")) == (1, 9, 0)
    assert p.ble_parse_answer(bytes.fromhex("444c02000a0101ff")) == (2, 10, 1)
    assert p.ble_parse_answer(b"DL\x01") is None
    assert p.ble_mac_from_manufacturer({0x3412: b"\x56\x78\x9a\xbc"}) == "12:34:56:78:9a:bc"
    assert p.normalize_mac("12-34-56-78-9A-BC") == "12:34:56:78:9a:bc"
    import pytest
    for bad in (lambda: p.ble_wifi_frame(1, "", "x"), lambda: p.ble_wifi_frame(1, "s" * 33, "x"),
                lambda: p.ble_wifi_frame(1, "s", "x" * 65), lambda: p.ble_broker_frame(1, "h", 1883, "0"),
                lambda: p.ble_broker_frame(1, "h" * 40, 1883, "1")):
        with pytest.raises(ValueError):
            bad()
