"""Integration tests with a mocked MQTT broker."""
import json

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_mqtt_message

from custom_components.polar_local.const import CONF_SERIAL, DOMAIN

SN = "AF05TEST0000000Q"
BASE = f"dl/PLAF109/{SN}/device"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


async def _setup(hass, mqtt_mock):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL: SN}, unique_id=SN, title="Polar")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _sent(mqtt_mock, kind):
    return [json.loads(c.args[1]) for c in mqtt_mock.async_publish.call_args_list
            if c.args[0] == f"{BASE}/{kind}/sub"]


def _eid(hass, platform, key):
    from homeassistant.helpers import entity_registry as er
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SN}_{key}")


async def test_heartbeat_ntp_echo_and_entities(hass, mqtt_mock):
    await hass.config.async_update(time_zone="Europe/Berlin")
    await _setup(hass, mqtt_mock)

    async_fire_mqtt_message(hass, f"{BASE}/ntp/post", json.dumps({"cmd": "NTP", "msgId": "n1", "ts": 0}))
    async_fire_mqtt_message(hass, f"{BASE}/heart/post", json.dumps(
        {"cmd": "HEARTBEAT", "rssi": -50, "temperature": 12.34, "count": 1}))
    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "ATTR_PUSH_EVENT", "msgId": "a1", "volume": 49, "closeDoorTime": 30,
         "lightSwitch": False, "soundSwitch": True, "platePosition": 2}))
    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "PET_DETECT_EVENT", "msgId": "p1", "type": "NEAR"}))
    await hass.async_block_till_done()

    ntp = _sent(mqtt_mock, "ntp")
    assert ntp and ntp[0]["msgId"] == "n1" and ntp[0]["timezoneOffsetSeconds"] in (3600, 7200)
    echoes = _sent(mqtt_mock, "event")
    assert [e["msgId"] for e in echoes] == ["a1"]  # PET_DETECT is not echoed

    assert hass.states.get(_eid(hass, "sensor", "temperature")).state == "12.3"
    assert hass.states.get(_eid(hass, "binary_sensor", "online")).state == "on"
    assert hass.states.get(_eid(hass, "binary_sensor", "pet_near")).state == "on"
    assert hass.states.get(_eid(hass, "select", "plate")).state == "plate_2"
    assert hass.states.get(_eid(hass, "number", "volume")).state == "49"
    assert hass.states.get(_eid(hass, "light", "indicator")).state == "off"


async def test_feeding_events_and_commands(hass, mqtt_mock):
    await _setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, f"{BASE}/heart/post", json.dumps({"cmd": "HEARTBEAT", "temperature": 12}))
    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "WET_GRAIN_OUTPUT_EVENT", "planId": 5, "plate": 1, "execStep": "OPEN_DOOR"}))
    await hass.async_block_till_done()
    lid = _eid(hass, "binary_sensor", "lid_open")
    assert hass.states.get(lid).state == "on"
    echo = _sent(mqtt_mock, "event")[-1]
    assert echo["execStep"] == "OPEN_DOOR" and "msgId" not in echo

    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call("switch", "turn_off",
                                   {"entity_id": _eid(hass, "switch", "lid")}, blocking=True)
    stop = _sent(mqtt_mock, "service")[-1]
    assert stop["cmd"] == "WET_FOOD_FEED_STOP_SERVICE" and stop["planId"] == 5

    await hass.services.async_call("number", "set_value",
                                   {"entity_id": _eid(hass, "number", "volume"), "value": 60}, blocking=True)
    cmd = _sent(mqtt_mock, "service")[-1]
    assert cmd["cmd"] == "ATTR_SET_SERVICE" and cmd["volume"] == 60
    async_fire_mqtt_message(hass, f"{BASE}/config/post", json.dumps(
        {"cmd": "ATTR_SET_SERVICE", "msgId": cmd["msgId"], "code": 0}))
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass, "number", "volume")).state == "60"

    await hass.services.async_call("button", "press",
                                   {"entity_id": _eid(hass, "button", "bell")}, blocking=True)
    assert _sent(mqtt_mock, "service")[-1]["action"] == "AUDIO"


async def test_set_plans_service(hass, mqtt_mock):
    await hass.config.async_update(time_zone="Europe/Berlin")
    await _setup(hass, mqtt_mock)
    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call(DOMAIN, "set_plans", {"plans": [
        {"plate": 3, "time": "19:00", "date": "2030-01-15", "duration": 30},
        {"plate": 1, "time": "07:00", "date": "2030-01-16"},
    ]}, blocking=True)
    sent = _sent(mqtt_mock, "service")
    assert sent[0]["plans"] == []
    plans = sent[1]["plans"]
    assert plans[0]["executionTime"] == "18:00" and plans[0]["executionDay"] == "2030-01-15"
    assert plans[1]["executionTime"] == "06:00" and plans[1]["feedingDuration"] == 5
    assert sent[0]["linkId"] == sent[1]["linkId"]
    state = hass.states.get(_eid(hass, "sensor", "next_plan"))
    assert state.state.startswith("2030-01-15T18:00")
    assert len(state.attributes["plans"]) == 2

    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "WET_GRAIN_OUTPUT_EVENT", "planId": plans[0]["planId"], "execStep": "GRAIN_END", "finished": True}))
    await hass.async_block_till_done()
    assert len(hass.states.get(_eid(hass, "sensor", "next_plan")).attributes["plans"]) == 1


async def test_device_start_sends_cloud_followups(hass, mqtt_mock, freezer):
    from datetime import timedelta
    from pytest_homeassistant_custom_component.common import async_fire_time_changed
    from homeassistant.util import dt as dt_util
    await _setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "DEVICE_START_EVENT", "msgId": "s1", "softwareVersion": "3.0.18",
         "hardwareVersion": "5.2.0", "mac": "B0:81:84:00:00:00"}))
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    cmds = [c["cmd"] for c in _sent(mqtt_mock, "service")]
    assert cmds[:2] == ["ATTR_SET_SERVICE", "GET_SOME_ATTR_SERVICE"]
    assert hass.states.get(_eid(hass, "sensor", "firmware")).state == "3.0.18"


async def test_config_flow(hass, mqtt_mock):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"serial": "bad!", "name": "x"})
    assert result["errors"] == {"serial": "invalid_serial"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"serial": SN.lower(), "name": "Polar"})
    assert result["type"] == "create_entry" and result["data"] == {"serial": SN}


async def test_binding_request_is_confirmed(hass, mqtt_mock):
    await _setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, f"{BASE}/system/post", json.dumps(
        {"cmd": "BINDING", "msgId": f"{SN}1", "ts": 1, "publicKey": "x"}))
    await hass.async_block_till_done()
    reply = _sent(mqtt_mock, "system")
    assert len(reply) == 1
    assert reply[0]["cmd"] == "BINDING" and reply[0]["msgId"] == f"{SN}1" and reply[0]["code"] == 0
    assert reply[0]["code"] != 2030 and reply[0]["linkId"]


async def test_cooling_entities_patched_firmware(hass, mqtt_mock):
    await _setup(hass, mqtt_mock)
    sw, tgt = _eid(hass, "switch", "cooling_enabled"), _eid(hass, "number", "cool_target")
    run, st = _eid(hass, "binary_sensor", "cooling"), _eid(hass, "sensor", "cool_state")

    # stock firmware: heartbeat without cooling fields -> entities unavailable
    async_fire_mqtt_message(hass, f"{BASE}/heart/post", json.dumps({"cmd": "HEARTBEAT", "temperature": 13.1}))
    await hass.async_block_till_done()
    for eid in (sw, tgt, run, st):
        assert hass.states.get(eid).state == "unavailable"

    async_fire_mqtt_message(hass, f"{BASE}/heart/post", json.dumps(
        {"cmd": "HEARTBEAT", "temperature": 12.75, "cooling": True, "coolState": 2,
         "coolSwitch": True, "coolTarget": 13}))
    await hass.async_block_till_done()
    assert hass.states.get(run).state == "on"
    assert hass.states.get(st).state == "cooling"
    assert hass.states.get(sw).state == "on"
    assert float(hass.states.get(tgt).state) == 13.0

    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call("switch", "turn_off", {"entity_id": sw}, blocking=True)
    cmd = _sent(mqtt_mock, "service")[-1]
    assert cmd["cmd"] == "ATTR_SET_SERVICE" and cmd["coolSwitch"] is False and cmd["coolAgingType"] == 1
    async_fire_mqtt_message(hass, f"{BASE}/config/post", json.dumps(
        {"cmd": "ATTR_SET_SERVICE", "msgId": cmd["msgId"], "code": 0}))
    await hass.async_block_till_done()
    assert hass.states.get(sw).state == "off"

    await hass.services.async_call("number", "set_value", {"entity_id": tgt, "value": 10.6}, blocking=True)
    cmd = _sent(mqtt_mock, "service")[-1]
    assert cmd["coolTimes"] == 105
    assert cmd["coolStartTimeUtc"] == "00:00" and cmd["coolEndTimeUtc"] == "00:00"
    async_fire_mqtt_message(hass, f"{BASE}/config/post", json.dumps(
        {"cmd": "ATTR_SET_SERVICE", "msgId": cmd["msgId"], "code": 0}))
    await hass.async_block_till_done()
    assert float(hass.states.get(tgt).state) == 10.5

    async_fire_mqtt_message(hass, f"{BASE}/heart/post", json.dumps(
        {"cmd": "HEARTBEAT", "temperature": 12.0, "cooling": False, "coolState": 4,
         "coolSwitch": False, "coolTarget": 10.5}))
    await hass.async_block_till_done()
    assert hass.states.get(run).state == "off" and hass.states.get(st).state == "error"


async def test_faults_resume_and_device_commands(hass, mqtt_mock):
    await _setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, f"{BASE}/heart/post", json.dumps({"cmd": "HEARTBEAT", "temperature": 12}))
    for code in (1018, 1001, 1026):
        async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
            {"cmd": "WET_GRAIN_MULTI_EVENT", "eventCode": code}))
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass, "binary_sensor", "fault_cooling")).state == "on"
    assert hass.states.get(_eid(hass, "binary_sensor", "fault_power_off")).state == "on"
    assert hass.states.get(_eid(hass, "binary_sensor", "fault_door_motor")).state == "on"
    faults = hass.states.get(_eid(hass, "sensor", "faults"))
    assert faults.state == "3" and faults.attributes["faults"] == ["cooling", "door_motor", "power_off"]
    assert hass.states.get(_eid(hass, "sensor", "last_event")).state == "Klappenmotor blockiert"

    # device clears cooling itself
    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "WET_GRAIN_MULTI_EVENT", "eventCode": 1031}))
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass, "binary_sensor", "fault_cooling")).state == "off"

    # acknowledge power loss via button; cleared after the device confirms
    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call("button", "press",
                                   {"entity_id": _eid(hass, "button", "resume_power_off")}, blocking=True)
    cmd = _sent(mqtt_mock, "service")[-1]
    assert cmd["cmd"] == "DEVICE_RESUME_SERVICE" and cmd["event"] == "POWER_OFF_OVER_8H"
    assert hass.states.get(_eid(hass, "binary_sensor", "fault_power_off")).state == "on"
    async_fire_mqtt_message(hass, f"{BASE}/service/post", json.dumps(
        {"cmd": "DEVICE_RESUME_SERVICE", "msgId": cmd["msgId"], "code": 0}))
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass, "binary_sensor", "fault_power_off")).state == "off"

    await hass.services.async_call(DOMAIN, "resume_fault", {"fault": "plate_motor"}, blocking=True)
    assert _sent(mqtt_mock, "service")[-1]["event"] == "DEVICE_CANNOT_ROTATE_EVENT"

    for key, expected in (("reboot", "DEVICE_REBOOT"), ("wifi_reconnect", "WIFI_RECONNECT_SERVICE")):
        await hass.services.async_call("button", "press", {"entity_id": _eid(hass, "button", key)}, blocking=True)
        assert _sent(mqtt_mock, "service")[-1]["cmd"] == expected

    # factory reset is disabled by default
    from homeassistant.helpers import entity_registry as er
    assert er.async_get(hass).async_get(_eid(hass, "button", "factory_reset")).disabled_by is not None

    psk = "x" * 12  # dummy Wi-Fi key
    await hass.services.async_call(DOMAIN, "change_wifi", {"ssid": "Net", "password": psk}, blocking=True)
    w = _sent(mqtt_mock, "service")[-1]
    assert w["cmd"] == "WIFI_CHANGE_SERVICE" and w["wifiSsid"] == "Net" and w["password"] == psk
    await hass.services.async_call(DOMAIN, "firmware_update",
                                   {"url": "http://10.0.0.2:8123/local/fw.bin", "version": "3.0.21"}, blocking=True)
    o = _sent(mqtt_mock, "ota")[-1]
    assert o == {**o, "cmd": "OTA_UPGRADE", "url": "http://10.0.0.2:8123/local/fw.bin",
                 "upgradeType": 1, "targetSoftwareVersion": "3.0.21"}

    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "DIAG_LOG_REPORT_EVENT", "msgId": "d1", "log": "TYPE=MQTT STG=3 ERR=0"}))
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass, "sensor", "diag_log")).state == "TYPE=MQTT STG=3 ERR=0"


async def test_schedules_ringer_and_settings(hass, mqtt_mock):
    await hass.config.async_update(time_zone="Europe/Berlin")
    await _setup(hass, mqtt_mock)
    async_fire_mqtt_message(hass, f"{BASE}/heart/post", json.dumps({"cmd": "HEARTBEAT", "temperature": 12}))
    async_fire_mqtt_message(hass, f"{BASE}/event/post", json.dumps(
        {"cmd": "ATTR_PUSH_EVENT", "msgId": "a1", "lightSwitch": True, "lightAgingType": 2,
         "lightingStartTimeUtc": "06:00", "lightingEndTimeUtc": "20:00", "lightingTimes": 840,
         "soundSwitch": True, "soundAgingType": 1, "soundStartTimeUtc": "08:00",
         "soundEndTimeUtc": "20:00", "ringerMode": "NORMAL", "temperatureCheckSwitch": False,
         "doorCheckSignalTime": 3, "doorStuckCurrent": 400}))
    await hass.async_block_till_done()
    assert hass.states.get(_eid(hass, "select", "light_mode")).state == "schedule"
    assert hass.states.get(_eid(hass, "select", "sound_mode")).state == "always"
    assert hass.states.get(_eid(hass, "select", "ringer_mode_select")).state == "normal"
    assert hass.states.get(_eid(hass, "switch", "temperature_check_switch")).state == "off"
    assert hass.states.get(_eid(hass, "number", "door_check_time_set")).state == "3"
    light_start = hass.states.get(_eid(hass, "time", "light_start")).state
    assert light_start in ("07:00:00", "08:00:00")  # UTC 06:00 in CET/CEST

    mqtt_mock.async_publish.reset_mock()
    # toggling the LED keeps the time window (AgingType 2)
    await hass.services.async_call("light", "turn_off",
                                   {"entity_id": _eid(hass, "light", "indicator")}, blocking=True)
    cmd = _sent(mqtt_mock, "service")[-1]
    assert cmd["lightSwitch"] is False and cmd["lightAgingType"] == 2

    from datetime import datetime
    from zoneinfo import ZoneInfo
    off = int(datetime.now(ZoneInfo("Europe/Berlin")).utcoffset().total_seconds() // 3600)
    await hass.services.async_call("time", "set_value", {
        "entity_id": _eid(hass, "time", "sound_start"), "time": "07:30:00"}, blocking=True)
    cmd = _sent(mqtt_mock, "service")[-1]
    assert cmd["soundStartTimeUtc"] == f"{7 - off:02d}:30" and cmd["soundEndTimeUtc"] == "20:00"
    assert cmd["soundAgingType"] == 1 and cmd["soundTimes"] == (20 * 60 - ((7 - off) * 60 + 30))
    assert cmd["soundSwitch"] is True

    await hass.services.async_call("select", "select_option", {
        "entity_id": _eid(hass, "select", "sound_mode"), "option": "schedule"}, blocking=True)
    assert _sent(mqtt_mock, "service")[-1]["soundAgingType"] == 2
    await hass.services.async_call("select", "select_option", {
        "entity_id": _eid(hass, "select", "ringer_mode_select"), "option": "smart"}, blocking=True)
    assert _sent(mqtt_mock, "service")[-1]["ringerMode"] == "SMART"
    await hass.services.async_call("switch", "turn_on", {
        "entity_id": _eid(hass, "switch", "temperature_check_switch")}, blocking=True)
    assert _sent(mqtt_mock, "service")[-1]["temperatureCheckSwitch"] is True
    await hass.services.async_call("number", "set_value", {
        "entity_id": _eid(hass, "number", "door_check_time_set"), "value": 5}, blocking=True)
    assert _sent(mqtt_mock, "service")[-1]["doorCheckSignalTime"] == 5

    # the ineffective IR timeout setting is gone
    assert _eid(hass, "number", "ir_timeout") is None

    await hass.services.async_call(DOMAIN, "set_plans", {"opt_code": "PLATE_POSTPONE", "plans": [
        {"plate": 2, "time": "07:00", "date": "2030-01-16", "enable_audio": True, "audio_times": 2}]},
        blocking=True)
    plan_cmd = _sent(mqtt_mock, "service")[-1]
    assert plan_cmd["optCode"] == "PLATE_POSTPONE"
    assert plan_cmd["plans"][0]["enableAudio"] is True and plan_cmd["plans"][0]["audioTimes"] == 2
