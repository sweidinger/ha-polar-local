"""Local "cloud" for one Polar: answers the device on Home Assistant's MQTT broker."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.components import mqtt
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import protocol as p
from .const import (
    DEFAULT_IR_TIMEOUT,
    DEFAULT_MAX_OPEN,
    DOMAIN,
    HEARTBEAT_COOL_FIELDS,
    HEARTBEAT_TIMEOUT,
    RESTORE_MAX_AGE,
    SETTING_KEYS,
    SIGNAL_UPDATE,
    WRITABLE_SETTING_KEYS,
)

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1


class PolarHub:
    """Talks to one Polar over Home Assistant's MQTT integration."""

    def __init__(self, hass: HomeAssistant, entry_id: str, serial: str) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.serial = serial
        self.base = p.base_topic(serial)
        self.signal = SIGNAL_UPDATE.format(entry_id)
        self._store: Store = Store(hass, STORE_VERSION, f"{DOMAIN}.{serial}")
        self._unsubs: list[CALLBACK_TYPE] = []
        self._last_heart: datetime | None = None
        self.state: dict[str, Any] = {
            "online": False, "temperature": None, "rssi": None, "plate": None,
            "lid_open": False, "step": None, "plan_id": None, "event_code": None,
            "pet_near": False, "firmware": None, "hardware": None, "mac": None,
            "last_seen": None, "zero_state": None, "ota_progress": None,
            "plans": [],
            # Kuehlstatus, nur von der gepatchten Firmware (>= 3.0.20) im Heartbeat
            "cooling": None, "cool_state": None, "cool_switch": None, "cool_target": None,
            "faults": {}, "event_text": None, "diag_log": None, "diag_log_at": None,
        }
        for key in SETTING_KEYS:
            self.state[key] = None
        self.prefs: dict[str, Any] = {
            "irSensorIdenTimeout": DEFAULT_IR_TIMEOUT,
            "maxOpen": DEFAULT_MAX_OPEN,
        }
        self._pending: dict[str, dict[str, Any]] = {}
        self._pending_resume: dict[str, str] = {}
        self._binding_hold = False
        self._held_binding: str | None = None
        # settings saved before Bluetooth provisioning, written back after the restart
        self._restore: dict[str, Any] | None = None

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.hass.config.time_zone)

    # ------------------------------------------------------------------ setup
    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        self.prefs.update(stored.get("prefs", {}))
        self._restore = stored.get("restore")
        for key, value in stored.get("last", {}).items():
            if key in self.state:
                self.state[key] = value
        self.state["irSensorIdenTimeout"] = self.prefs["irSensorIdenTimeout"]
        self._unsubs.append(await mqtt.async_subscribe(
            self.hass, f"{self.base}/+/post", self._on_message, qos=1))
        self._unsubs.append(async_track_time_interval(
            self.hass, self._watchdog, timedelta(seconds=15)))

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._save()

    async def _save(self) -> None:
        last = {k: self.state[k] for k in
                (*SETTING_KEYS, "plate", "firmware", "hardware", "mac", "plans", "faults")
                if self.state.get(k) is not None}
        data: dict[str, Any] = {"prefs": self.prefs, "last": last}
        if self._restore:
            data["restore"] = self._restore
        await self._store.async_save(data)

    @callback
    def _changed(self) -> None:
        async_dispatcher_send(self.hass, self.signal)
        self.hass.async_create_task(self._save())

    # ------------------------------------------------------------ device -> HA
    async def _publish(self, kind: str, payload: dict[str, Any]) -> None:
        payload.setdefault("ts", p.now_ms())
        _LOGGER.debug("-> %s %s", kind, payload)
        await mqtt.async_publish(self.hass, f"{self.base}/{kind}/sub",
                                 json.dumps(payload), qos=0, retain=False)

    @callback
    def _on_message(self, msg: mqtt.ReceiveMessage) -> None:
        if msg.retain:
            return
        try:
            data = json.loads(msg.payload)
        except ValueError:
            _LOGGER.warning("Polar sent invalid JSON on %s", msg.topic)
            return
        if not isinstance(data, dict):
            return
        kind = msg.topic.rsplit("/", 2)[-2]
        cmd = data.get("cmd", "")
        _LOGGER.debug("<- %s %s", kind, data)
        s = self.state
        s["last_seen"] = dt_util.utcnow().isoformat()

        if kind == "heart" and cmd == "HEARTBEAT":
            self._last_heart = dt_util.utcnow()
            if data.get("temperature") is not None:
                s["temperature"] = round(float(data["temperature"]), 1)
            s["rssi"] = data.get("rssi")
            s["online"] = True
            for src, dst in HEARTBEAT_COOL_FIELDS.items():
                if src in data:
                    s[dst] = data[src]
        elif kind == "system" and cmd == "BINDING":
            # The device asks for binding after a reset or a lost binding state and
            # stays in that loop (no plans, no cooling) until the cloud answers.
            # While Bluetooth provisioning runs the answer is held back: a bound
            # device leaves provisioning mode at once.
            if self._binding_hold:
                self._held_binding = data.get("msgId", "")
                _LOGGER.info("Polar %s requests binding, held during provisioning", self.serial)
            else:
                _LOGGER.info("Polar %s requests binding, confirming locally", self.serial)
                self.hass.async_create_task(
                    self._publish("system", p.binding_reply(data.get("msgId", ""))))
        elif kind == "ntp" and cmd == "NTP":
            self.hass.async_create_task(
                self._publish("ntp", p.ntp_reply(data.get("msgId", ""), self.tz)))
        elif kind == "event":
            self._event(cmd, data)
            echo = p.event_echo(data)
            if echo:
                self.hass.async_create_task(self._publish("event", echo))
        elif kind == "config" and cmd == "ATTR_SET_SERVICE":
            change = self._pending.pop(data.get("msgId", ""), None)
            if change and data.get("code") == 0:
                s.update(change)
            elif change:
                _LOGGER.warning("Polar rejected %s: %s", change, data)
        elif kind == "service" and cmd == "ATTR_PUSH_EVENT":
            self._attrs(data)
        elif cmd == "DEVICE_RESUME_SERVICE":
            fault = self._pending_resume.pop(data.get("msgId", ""), None)
            if fault and data.get("code") == 0:
                s["faults"] = {**s["faults"], fault: False}
        elif kind == "ota" and cmd == "OTA_PROGRESS":
            s["ota_progress"] = data.get("progress")
        self._changed()

    def _attrs(self, d: dict[str, Any]) -> None:
        s = self.state
        if "platePosition" in d:
            s["plate"] = d["platePosition"]
        if "zeroState" in d:
            s["zero_state"] = d["zeroState"]
        for key in SETTING_KEYS:
            if key in d:
                s[key] = d[key]

    def _event(self, cmd: str, d: dict[str, Any]) -> None:
        s = self.state
        if cmd == "ATTR_PUSH_EVENT":
            self._attrs(d)
        elif cmd == "DEVICE_START_EVENT":
            s["firmware"] = d.get("softwareVersion")
            s["hardware"] = d.get("hardwareVersion")
            s["mac"] = d.get("mac")
            s["lid_open"] = False
            s["ota_progress"] = None
            async_call_later(self.hass, 1, self._after_start)
        elif cmd == "WET_GRAIN_OUTPUT_EVENT":
            step = d.get("execStep")
            s["step"] = step
            s["plan_id"] = d.get("planId", s["plan_id"])
            if step == "OPEN_DOOR":
                s["lid_open"] = True
            elif step in ("CLOSE_DOOR", "GRAIN_END"):
                s["lid_open"] = False
            if "plate" in d:
                s["plate"] = d["plate"]
            if step == "GRAIN_END":
                self._drop_plan(d.get("planId"))
        elif cmd == "WET_GRAIN_MULTI_EVENT":
            code = d.get("eventCode")
            s["event_code"] = code
            s["event_text"] = p.EVENT_CODES.get(code)
            faults = dict(s["faults"])
            for fault, (raise_codes, clear_codes) in p.FAULTS.items():
                if code in raise_codes:
                    faults[fault] = True
                elif code in clear_codes:
                    faults[fault] = False
            s["faults"] = faults
        elif cmd == "DIAG_LOG_REPORT_EVENT":
            s["diag_log"] = d.get("log")
            s["diag_log_at"] = dt_util.utcnow().isoformat()
        elif cmd == "PET_DETECT_EVENT":
            s["pet_near"] = d.get("type") == "NEAR"

    def _drop_plan(self, plan_id: int | None) -> None:
        self.state["plans"] = [x for x in self.state["plans"] if x.get("planId") != plan_id]

    async def _after_start(self, _now: datetime | None = None) -> None:
        """What the Petlibro cloud does after every DEVICE_START_EVENT."""
        await self._publish("service", p.service(
            "ATTR_SET_SERVICE", irSensorIdenTimeout=self.prefs["irSensorIdenTimeout"], code=0))
        await self.async_refresh()
        if self._restore:
            # give the device time for its own start ATTR_PUSH (firmware defaults)
            async_call_later(self.hass, 5, self._apply_restore)

    # ------------------------------------------------- settings snapshot/restore
    def snapshot_settings(self) -> dict[str, Any]:
        """Everything UNBIND resets: writable settings, cooling and plans."""
        s = self.state
        snap: dict[str, Any] = {
            "at": dt_util.utcnow().isoformat(),
            "attrs": {k: s[k] for k in WRITABLE_SETTING_KEYS if s.get(k) is not None},
            "plans": list(s.get("plans") or []),
        }
        if s.get("cool_target") is not None:
            snap["cool_target"] = s["cool_target"]
        if s.get("cool_switch") is not None:
            snap["cool_switch"] = bool(s["cool_switch"])
        return snap

    async def _apply_restore(self, _now: datetime | None = None) -> None:
        snap, self._restore = self._restore, None
        if not snap:
            return
        try:
            age = (dt_util.utcnow() - dt_util.parse_datetime(snap["at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            age = RESTORE_MAX_AGE + 1
        if age > RESTORE_MAX_AGE:
            _LOGGER.warning("Polar %s: settings snapshot is %.0f s old, not restored",
                            self.serial, age)
            self._changed()
            return
        _LOGGER.info("Polar %s: restoring %d settings after provisioning",
                     self.serial, len(snap.get("attrs", {})))
        if snap.get("attrs"):
            await self.async_set_attr(**snap["attrs"])
        if snap.get("cool_target") is not None:
            try:
                await self.async_set_cool_target(snap["cool_target"])
            except ValueError:
                pass
        if snap.get("cool_switch") is not None:
            await self.async_set_cooling(snap["cool_switch"])
        if snap.get("plans"):
            await self.async_set_plans(snap["plans"])
        self._changed()

    @callback
    def _watchdog(self, _now: datetime) -> None:
        alive = self._last_heart is not None and \
            (dt_util.utcnow() - self._last_heart).total_seconds() < HEARTBEAT_TIMEOUT
        if alive != self.state["online"]:
            self.state["online"] = alive
            self._changed()

    # ------------------------------------------------------------ HA -> device
    async def async_refresh(self) -> None:
        await self._publish("service", p.service(
            "GET_SOME_ATTR_SERVICE", attrKeys=["platePosition"], code=0))

    async def async_set_attr(self, **fields: Any) -> None:
        """ATTR_SET_SERVICE; state is updated when the device confirms with code 0."""
        cmd = p.service("ATTR_SET_SERVICE", **fields)
        # keep a configured time window when only the switch changes
        if "lightSwitch" in fields and "lightAgingType" not in fields:
            cmd["lightAgingType"] = self.state.get("lightAgingType") or p.AGING_ALWAYS
        if "soundSwitch" in fields and "soundAgingType" not in fields:
            cmd["soundAgingType"] = self.state.get("soundAgingType") or p.AGING_ALWAYS
        local = {k: v for k, v in fields.items() if k == "irSensorIdenTimeout"}
        if local:
            self.prefs.update(local)
            self.state.update(local)
        self._pending[cmd["msgId"]] = {k: v for k, v in fields.items()}
        await self._publish("service", cmd)
        self._changed()

    async def async_set_cooling(self, enabled: bool) -> None:
        """Enable/disable cooling (needs the patched firmware >= 3.0.20)."""
        cmd = p.service("ATTR_SET_SERVICE", coolSwitch=bool(enabled), coolAgingType=1)
        self._pending[cmd["msgId"]] = {"cool_switch": bool(enabled)}
        await self._publish("service", cmd)

    async def async_set_cool_target(self, celsius: float) -> None:
        """Cooling set point (switch-on temperature, off 1.0 C below)."""
        cmd = p.service("ATTR_SET_SERVICE", **p.cool_target_fields(celsius))
        self._pending[cmd["msgId"]] = {"cool_target": p.snap_cool_target(celsius)}
        await self._publish("service", cmd)

    async def async_set_window(self, kind: str, mode: int | None = None,
                               start: Any = None, end: Any = None) -> None:
        """LED/sound schedule. ``start``/``end`` are local datetime.time values."""
        sw, aging, k_start, k_end, k_times = p.WINDOWS[kind]
        s = self.state
        t_start = p.local_to_utc_hhmm(start, self.tz) if start is not None \
            else (s.get(k_start) or "00:00")
        t_end = p.local_to_utc_hhmm(end, self.tz) if end is not None \
            else (s.get(k_end) or "00:00")
        fields: dict[str, Any] = {
            sw: bool(s.get(sw)) if s.get(sw) is not None else True,
            aging: mode if mode is not None else (s.get(aging) or p.AGING_ALWAYS),
            k_start: t_start, k_end: t_end, k_times: p.window_minutes(t_start, t_end),
        }
        await self.async_set_attr(**fields)

    async def _command(self, cmd: str, kind: str = "service", **fields: Any) -> dict[str, Any]:
        payload = p.service(cmd, **fields)
        await self._publish(kind, payload)
        return payload

    async def async_reboot(self) -> None:
        await self._command("DEVICE_REBOOT")

    async def async_wifi_reconnect(self) -> None:
        await self._command("WIFI_RECONNECT_SERVICE")

    async def async_resume(self, kind: str) -> None:
        """Acknowledge a device fault (DEVICE_RESUME_SERVICE)."""
        payload = await self._command("DEVICE_RESUME_SERVICE", event=p.RESUME_EVENTS[kind])
        fault = p.RESUME_CLEARS.get(kind)
        if fault:
            self._pending_resume[payload["msgId"]] = fault

    async def async_factory_reset(self) -> None:
        """RESTORE: erases settings, statistics and plans on the device (keeps binding)."""
        await self._command("RESTORE")
        self.state["plans"] = []
        self._changed()

    async def async_unbind(self) -> None:
        """UNBIND: the device stops cooling and opens Bluetooth/AP provisioning until bound again."""
        await self._command("UNBIND")

    def _set_binding_hold(self, hold: bool) -> None:
        self._binding_hold = hold
        if not hold and self._held_binding is not None:
            msg_id, self._held_binding = self._held_binding, None
            _LOGGER.info("Polar %s: answering the held binding request", self.serial)
            self.hass.async_create_task(self._publish("system", p.binding_reply(msg_id)))

    async def async_ble_provision(self, *, ssid: str, psk: str, host: str, port: int,
                                  user_id: str, enter_setup: bool, match_mac: bool,
                                  find_timeout: float,
                                  restore_settings: bool = True) -> dict[str, Any]:
        """Re-provision this Polar over Bluetooth (Wi-Fi + broker), binding stays local.

        UNBIND resets the device settings to firmware defaults. With
        ``restore_settings`` they are saved first and written back after the
        device has restarted (next DEVICE_START_EVENT).
        """
        from .ble_provision import async_provision

        mac = p.normalize_mac(self.state.get("mac")) if match_mac else None
        snap = self.snapshot_settings() if restore_settings and enter_setup else None
        self._set_binding_hold(True)
        try:
            if enter_setup:
                await self.async_unbind()
            result = await async_provision(
                self.hass, ssid=ssid, psk=psk, host=host, port=port,
                user_id=user_id, mac=mac, find_timeout=find_timeout)
        except BaseException:
            if snap:
                # the device was reset by UNBIND anyway: restore once it is back
                self._restore = snap
                await self._save()
            raise
        else:
            if snap:
                self._restore = snap
                await self._save()
        finally:
            self._set_binding_hold(False)
        out = result.as_dict()
        out["restore_settings"] = len(snap["attrs"]) if snap else 0
        return out

    async def async_change_wifi(self, ssid: str, psk: str) -> None:
        await self._command("WIFI_CHANGE_SERVICE", **p.wifi_change_fields(ssid, psk))

    async def async_firmware_update(self, url: str, version: str) -> None:
        await self._command("OTA_UPGRADE", kind="ota", url=url, upgradeType=1,
                            targetSoftwareVersion=version)

    async def async_set_max_open(self, minutes: int) -> None:
        self.prefs["maxOpen"] = int(minutes)
        self._changed()

    async def async_feed_now(self, plate: int | None = None,
                             duration: int | None = None) -> None:
        plate = plate or self.state.get("plate") or 1
        duration = duration or int(self.prefs["maxOpen"])
        await self._publish("service", p.service(
            "WET_GRAIN_FEEDING_PLAN_SERVICE",
            plans=[p.feed_now_plan(plate, duration, dt_util.now())]))

    async def async_stop_feeding(self) -> None:
        await self._publish("service", p.service(
            "WET_FOOD_FEED_STOP_SERVICE",
            planId=self.state.get("plan_id") or p.MANUAL_PLAN_ID))

    async def async_set_plans(self, plans: list[dict[str, Any]],
                              opt_code: str | None = None) -> None:
        """Replace all plans on the device (empty list first, like the app)."""
        link = p.new_id()
        extra = {"optCode": opt_code} if opt_code else {}
        await self._publish("service", {**p.service(
            "WET_GRAIN_FEEDING_PLAN_SERVICE", plans=[]), "linkId": link})
        if plans:
            await self._publish("service", {**p.service(
                "WET_GRAIN_FEEDING_PLAN_SERVICE", plans=plans, **extra), "linkId": link})
        self.state["plans"] = sorted(
            plans, key=lambda x: (x["executionDay"], x["executionTime"]))
        self._changed()

    async def async_set_plate(self, plate: int) -> None:
        await self._publish("service", p.service("SET_PLATE_POS_SERVICE", platePosition=plate))

    async def async_bell(self) -> None:
        await self._publish("service", p.service("DEVICE_FUNCTION_TEST_SERVICE", action="AUDIO"))

    async def async_send(self, kind: str, payload: dict[str, Any]) -> None:
        payload = dict(payload)
        payload.setdefault("msgId", p.new_id())
        payload.setdefault("linkId", p.new_id())
        await self._publish(kind, payload)

    # ---------------------------------------------------------------- helpers
    def next_plan(self) -> datetime | None:
        """Start of the next stored plan (aware UTC), or None."""
        now = dt_util.utcnow()
        times = []
        for plan in self.state["plans"]:
            try:
                when = datetime.strptime(
                    f"{plan['executionDay']} {plan['executionTime']}", "%Y-%m-%d %H:%M"
                ).replace(tzinfo=dt_util.UTC)
            except (KeyError, ValueError):
                continue
            if when >= now - timedelta(minutes=int(plan.get("feedingDuration", 0))):
                times.append(when)
        return min(times) if times else None
