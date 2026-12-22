"""Sensors."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import COOL_STATES
from .entity import PolarCoolingEntity, PolarDeviceEntity, PolarEntity

DIAG = EntityCategory.DIAGNOSTIC

# key: (state field, device class, state class, unit, category, device-entity?)
SIMPLE = {
    "temperature": ("temperature", SensorDeviceClass.TEMPERATURE, SensorStateClass.MEASUREMENT,
                    UnitOfTemperature.CELSIUS, None, True),
    "rssi": ("rssi", SensorDeviceClass.SIGNAL_STRENGTH, SensorStateClass.MEASUREMENT,
             SIGNAL_STRENGTH_DECIBELS_MILLIWATT, DIAG, True),
    "last_step": ("step", None, None, None, DIAG, False),
    "event_code": ("event_code", None, None, None, DIAG, False),
    "firmware": ("firmware", None, None, None, DIAG, False),
    "last_event": ("event_text", None, None, None, DIAG, False),
    "ota_progress": ("ota_progress", None, None, "%", DIAG, False),
    "wifi_ssid": ("wifiSsid", None, None, None, DIAG, False),
    "power_type": ("powerType", None, None, None, DIAG, False),
    "auto_threshold": ("autoThreshold", None, None, None, DIAG, False),
    "food_grating": ("foodGratingSwitch", None, None, None, DIAG, False),
    "zero_state": ("zero_state", None, None, None, DIAG, False),
}
# raw values of unknown meaning -> disabled by default
DISABLED = {"auto_threshold", "food_grating"}


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    t = entry.title
    entities: list = []
    for key, (field, dc, sc, unit, cat, dev) in SIMPLE.items():
        cls = DeviceSimpleSensor if dev else SimpleSensor
        ent = cls(hub, key, t, field, dc, sc, unit, cat)
        if key in DISABLED:
            ent._attr_entity_registry_enabled_default = False
        entities.append(ent)
    entities += [LastSeen(hub, "last_seen", t), NextPlan(hub, "next_plan", t),
                 CoolState(hub, "cool_state", t), Faults(hub, "faults", t),
                 DiagLog(hub, "diag_log", t), Battery(hub, "battery_level", t)]
    async_add_entities(entities)


class SimpleSensor(PolarEntity, SensorEntity):
    def __init__(self, hub, key, title, field, dc, sc, unit, cat) -> None:
        super().__init__(hub, key, title)
        self._field = field
        self._attr_device_class = dc
        self._attr_state_class = sc
        self._attr_native_unit_of_measurement = unit
        self._attr_entity_category = cat

    @property
    def native_value(self) -> Any:
        return self.s.get(self._field)


class DeviceSimpleSensor(PolarDeviceEntity, SimpleSensor):
    pass


class LastSeen(PolarEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = DIAG

    @property
    def native_value(self) -> datetime | None:
        value = self.s.get("last_seen")
        return dt_util.parse_datetime(value) if value else None


class NextPlan(PolarEntity, SensorEntity):
    """Next feeding plan written by this integration (start time)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        return self.hub.next_plan()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        out = []
        for plan in self.s.get("plans", []):
            try:
                when = datetime.strptime(f"{plan['executionDay']} {plan['executionTime']}",
                                         "%Y-%m-%d %H:%M").replace(tzinfo=dt_util.UTC)
            except (KeyError, ValueError):
                continue
            out.append({"start": dt_util.as_local(when).isoformat(), "plate": plan.get("plate"),
                        "duration": plan.get("feedingDuration"), "plan_id": plan.get("planId")})
        return {"plans": out}


class CoolState(PolarCoolingEntity, SensorEntity):
    """State of the cooling controller (patched firmware >= 3.0.20)."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(COOL_STATES.values())
    _attr_entity_category = DIAG

    @property
    def native_value(self) -> str | None:
        value = self.s.get("cool_state")
        return None if value is None else COOL_STATES.get(int(value))


class Faults(PolarEntity, SensorEntity):
    """Number of active device faults; names as attribute."""

    _attr_entity_category = DIAG
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        return sum(1 for on in self.s.get("faults", {}).values() if on)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"faults": sorted(k for k, on in self.s.get("faults", {}).items() if on)}


class DiagLog(PolarEntity, SensorEntity):
    """Last DIAG_LOG_REPORT_EVENT (Wi-Fi/MQTT diagnostics)."""

    _attr_entity_category = DIAG

    @property
    def native_value(self) -> str | None:
        log = self.s.get("diag_log")
        if log is None:
            return None
        text = log if isinstance(log, str) else str(log)
        return text[:250]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"log": self.s.get("diag_log"), "received": self.s.get("diag_log_at")}


class Battery(PolarEntity, SensorEntity):
    """AA battery level (electricQuantity); meaningless without batteries."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = "%"
    _attr_entity_category = DIAG
    _attr_entity_registry_enabled_default = False

    @property
    def native_value(self) -> Any:
        return self.s.get("electricQuantity")
