"""Numbers: device settings (ATTR_SET_SERVICE) and the local max open duration."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfElectricCurrent, UnitOfTemperature, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as p
from .entity import PolarCoolingEntity, PolarDeviceEntity, PolarEntity

# key: (attribute, min, max, unit, enabled by default)
# irSensorIdenTimeout is not in firmware 3.0.18 at all (the cloud sends it, the device
# ignores it), so it is not offered as a setting.
SETTINGS = {
    "volume": ("volume", 0, 100, None, True),
    "close_delay": ("closeDoorTime", 0, 300, UnitOfTime.SECONDS, True),
    "ringer_interval": ("ringerInterval", 0, 60, UnitOfTime.MINUTES, True),
    "ringer_duration": ("ringerDuration", 0, 60, UnitOfTime.MINUTES, True),
    "door_check_time_set": ("doorCheckSignalTime", 0, 600, UnitOfTime.SECONDS, True),
    "door_nocheck_time_set": ("doorNotcheckSignalTime", 0, 600, UnitOfTime.SECONDS, True),
    # anti-pinch thresholds: wrong values can hurt the pet -> disabled by default
    "door_stuck_current_set": ("doorStuckCurrent", 0, 2000, UnitOfElectricCurrent.MILLIAMPERE, False),
    "plate_stuck_current_set": ("plateStuckCurrent", 0, 2000, UnitOfElectricCurrent.MILLIAMPERE, False),
}


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    entities: list = [SettingNumber(hub, key, entry.title, *cfg) for key, cfg in SETTINGS.items()]
    entities.append(MaxOpenNumber(hub, "max_open", entry.title))
    entities.append(CoolTargetNumber(hub, "cool_target", entry.title))
    async_add_entities(entities)


class SettingNumber(PolarDeviceEntity, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_step = 1

    def __init__(self, hub, key, title, attr, lo, hi, unit, enabled) -> None:
        super().__init__(hub, key, title)
        self._attr = attr
        self._attr_native_min_value = lo
        self._attr_native_max_value = hi
        self._attr_native_unit_of_measurement = unit
        self._attr_entity_registry_enabled_default = enabled

    @property
    def native_value(self) -> float | None:
        return self.s.get(self._attr)

    async def async_set_native_value(self, value: float) -> None:
        await self.hub.async_set_attr(**{self._attr: int(value)})


class MaxOpenNumber(PolarEntity, NumberEntity):
    """How long the lid switch opens the lid (stored in HA, not on the device)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 1
    _attr_native_max_value = 240
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    @property
    def native_value(self) -> float:
        return self.hub.prefs["maxOpen"]

    async def async_set_native_value(self, value: float) -> None:
        await self.hub.async_set_max_open(int(value))


class CoolTargetNumber(PolarCoolingEntity, NumberEntity):
    """Cooling switch-on temperature; off 1.0 C below (patched firmware >= 3.0.20)."""

    _attr_mode = NumberMode.BOX
    _attr_native_min_value = p.COOL_TARGET_MIN
    _attr_native_max_value = p.COOL_TARGET_MAX
    _attr_native_step = 0.5
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    @property
    def native_value(self) -> float | None:
        return self.s.get("cool_target")

    async def async_set_native_value(self, value: float) -> None:
        await self.hub.async_set_cool_target(value)
