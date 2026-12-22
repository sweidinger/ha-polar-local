"""PETLIBRO Polar wet food feeder, fully local via Home Assistant's MQTT broker."""
from __future__ import annotations

from datetime import datetime, timedelta

import voluptuous as vol

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from . import protocol as p
from .const import (
    CONF_SERIAL,
    DOMAIN,
    SERVICE_BLE_PROVISION,
    SERVICE_CHANGE_WIFI,
    SERVICE_CLEAR_PLANS,
    SERVICE_FEED_NOW,
    SERVICE_FIRMWARE_UPDATE,
    SERVICE_RESUME,
    SERVICE_SEND_COMMAND,
    SERVICE_SET_PLANS,
    SERVICE_STOP,
)
from .hub import PolarHub

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

type PolarConfigEntry = ConfigEntry[PolarHub]

PLAN_SCHEMA = vol.Schema({
    vol.Required("plate"): vol.All(vol.Coerce(int), vol.In(p.PLATES)),
    vol.Required("time"): cv.time,
    vol.Optional("date"): cv.date,
    vol.Optional("duration", default=5): vol.All(vol.Coerce(int), vol.Range(1, 240)),
    vol.Optional("need_thaw"): cv.boolean,
    vol.Optional("enable_audio"): cv.boolean,
    vol.Optional("audio_times"): vol.All(vol.Coerce(int), vol.Range(0, 10)),
})

SET_PLANS_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Required("plans"): vol.All(cv.ensure_list, [PLAN_SCHEMA]),
    vol.Optional("opt_code"): cv.string,
})
DEVICE_ONLY_SCHEMA = vol.Schema({vol.Optional("device_id"): cv.string})
FEED_NOW_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Optional("plate"): vol.All(vol.Coerce(int), vol.In(p.PLATES)),
    vol.Optional("duration"): vol.All(vol.Coerce(int), vol.Range(1, 240)),
})
RESUME_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Required("fault"): vol.In(list(p.RESUME_EVENTS)),
})
WIFI_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Required("ssid"): vol.All(cv.string, vol.Length(min=1, max=32)),
    vol.Required("password"): vol.All(cv.string, vol.Length(max=64)),
})
OTA_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Required("url"): cv.url,
    vol.Required("version"): vol.All(cv.string, vol.Length(min=1, max=31)),
})
BLE_PROVISION_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Required("ssid"): vol.All(cv.string, vol.Length(min=1, max=32)),
    vol.Required("password"): vol.All(cv.string, vol.Length(max=64)),
    vol.Optional("host"): cv.string,
    vol.Optional("port", default=1883): cv.port,
    vol.Optional("user_id", default="1"): vol.All(cv.string, vol.Match(r"^[1-9][0-9]{0,9}$")),
    vol.Optional("enter_setup", default=True): cv.boolean,
    vol.Optional("match_mac", default=True): cv.boolean,
    vol.Optional("restore_settings", default=True): cv.boolean,
    vol.Optional("timeout", default=120): vol.All(vol.Coerce(int), vol.Range(10, 600)),
})
SEND_SCHEMA = vol.Schema({
    vol.Optional("device_id"): cv.string,
    vol.Optional("topic", default="service"): vol.In(["service", "config", "ota", "event", "ntp", "system"]),
    vol.Required("payload"): dict,
})


async def async_setup_entry(hass: HomeAssistant, entry: PolarConfigEntry) -> bool:
    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise ConfigEntryNotReady("MQTT integration is not available")
    hub = PolarHub(hass, entry.entry_id, entry.data[CONF_SERIAL])
    await hub.async_start()
    entry.runtime_data = hub
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PolarConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_stop()
    return ok


def _hub_for(hass: HomeAssistant, call: ServiceCall) -> PolarHub:
    entries = [e for e in hass.config_entries.async_entries(DOMAIN)
               if getattr(e, "runtime_data", None) is not None]
    device_id = call.data.get("device_id")
    if device_id:
        device = dr.async_get(hass).async_get(device_id)
        if device:
            for entry in entries:
                if entry.entry_id in device.config_entries:
                    return entry.runtime_data
        raise ServiceValidationError(f"No Polar found for device {device_id}")
    if len(entries) != 1:
        raise ServiceValidationError("Several Polars configured, please pass device_id")
    return entries[0].runtime_data


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_SET_PLANS):
        return

    async def set_plans(call: ServiceCall) -> None:
        hub = _hub_for(hass, call)
        now = dt_util.now()
        plans = []
        for item in call.data["plans"]:
            day = item.get("date")
            when = datetime.combine(day or now.date(), item["time"], tzinfo=now.tzinfo)
            if day is None and when <= now:
                when += timedelta(days=1)
            entry = p.plan_entry(item["plate"], when, item["duration"],
                                 need_thaw=item.get("need_thaw"))
            if "enable_audio" in item:
                entry["enableAudio"] = item["enable_audio"]
            if "audio_times" in item:
                entry["audioTimes"] = item["audio_times"]
            plans.append(entry)
        await hub.async_set_plans(plans, opt_code=call.data.get("opt_code"))

    async def clear_plans(call: ServiceCall) -> None:
        await _hub_for(hass, call).async_set_plans([])

    async def feed_now(call: ServiceCall) -> None:
        await _hub_for(hass, call).async_feed_now(call.data.get("plate"), call.data.get("duration"))

    async def stop(call: ServiceCall) -> None:
        await _hub_for(hass, call).async_stop_feeding()

    async def send(call: ServiceCall) -> None:
        payload = call.data["payload"]
        if not isinstance(payload.get("cmd"), str):
            raise ServiceValidationError("payload needs a 'cmd'")
        await _hub_for(hass, call).async_send(call.data["topic"], payload)

    hass.services.async_register(DOMAIN, SERVICE_SET_PLANS, set_plans, schema=SET_PLANS_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CLEAR_PLANS, clear_plans, schema=DEVICE_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_FEED_NOW, feed_now, schema=FEED_NOW_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_STOP, stop, schema=DEVICE_ONLY_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SEND_COMMAND, send, schema=SEND_SCHEMA)

    async def resume(call: ServiceCall) -> None:
        await _hub_for(hass, call).async_resume(call.data["fault"])

    async def change_wifi(call: ServiceCall) -> None:
        await _hub_for(hass, call).async_change_wifi(call.data["ssid"], call.data["password"])

    async def firmware_update(call: ServiceCall) -> None:
        await _hub_for(hass, call).async_firmware_update(call.data["url"], call.data["version"])

    hass.services.async_register(DOMAIN, SERVICE_RESUME, resume, schema=RESUME_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CHANGE_WIFI, change_wifi, schema=WIFI_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_FIRMWARE_UPDATE, firmware_update, schema=OTA_SCHEMA)

    async def ble_provision(call: ServiceCall) -> ServiceResponse:
        from homeassistant.components.network import async_get_source_ip

        from .ble_provision import ProvisionError

        hub = _hub_for(hass, call)
        host = call.data.get("host") or await async_get_source_ip(hass)
        try:
            return await hub.async_ble_provision(
                ssid=call.data["ssid"], psk=call.data["password"], host=host,
                port=call.data["port"], user_id=call.data["user_id"],
                enter_setup=call.data["enter_setup"], match_mac=call.data["match_mac"],
                find_timeout=call.data["timeout"],
                restore_settings=call.data["restore_settings"])
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        except ProvisionError:
            raise

    hass.services.async_register(DOMAIN, SERVICE_BLE_PROVISION, ble_provision,
                                 schema=BLE_PROVISION_SCHEMA,
                                 supports_response=SupportsResponse.OPTIONAL)
