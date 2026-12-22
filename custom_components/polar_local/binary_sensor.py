"""Binary sensors: lid open, pet at bowl, connected, cooling, device faults."""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as p
from .entity import PolarCoolingEntity, PolarDeviceEntity, PolarEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    t = entry.title
    async_add_entities([
        StateBinary(hub, "lid_open", t, "lid_open", BinarySensorDeviceClass.DOOR),
        StateBinary(hub, "pet_near", t, "pet_near", BinarySensorDeviceClass.OCCUPANCY),
        Connected(hub, "online", t),
        Cooling(hub, "cooling", t),
        *(Fault(hub, f"fault_{fault}", t, fault) for fault in p.FAULTS),
    ])


class StateBinary(PolarDeviceEntity, BinarySensorEntity):
    def __init__(self, hub, key, title, field, device_class, category=None) -> None:
        super().__init__(hub, key, title)
        self._field = field
        self._attr_device_class = device_class
        self._attr_entity_category = category

    @property
    def is_on(self) -> bool | None:
        value = self.s.get(self._field)
        return None if value is None else bool(value)


class Connected(PolarEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        return bool(self.s.get("online"))


class Cooling(PolarCoolingEntity, BinarySensorEntity):
    """Cooling element running (patched firmware >= 3.0.20)."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING

    @property
    def is_on(self) -> bool | None:
        value = self.s.get("cooling")
        return None if value is None else bool(value)


class Fault(PolarEntity, BinarySensorEntity):
    """Device fault from WET_GRAIN_MULTI_EVENT codes; cleared by the device or by
    acknowledging it with the matching button."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub, key, title, fault) -> None:
        super().__init__(hub, key, title)
        self._fault = fault

    @property
    def is_on(self) -> bool:
        return bool(self.s.get("faults", {}).get(self._fault))
