"""Selects: plate position, ringer mode, LED/sound schedule mode."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as p
from .const import PLATE_OPTIONS
from .entity import PolarDeviceEntity

MODE_OPTIONS = ["always", "schedule"]
RINGER_OPTIONS = ["normal", "smart"]


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    t = entry.title
    async_add_entities([
        PlateSelect(hub, "plate", t),
        RingerModeSelect(hub, "ringer_mode_select", t),
        WindowModeSelect(hub, "light_mode", t, "light"),
        WindowModeSelect(hub, "sound_mode", t, "sound"),
    ])


class PlateSelect(PolarDeviceEntity, SelectEntity):
    _attr_options = PLATE_OPTIONS

    @property
    def current_option(self) -> str | None:
        plate = self.s.get("plate")
        return PLATE_OPTIONS[plate - 1] if plate in (1, 2, 3) else None

    async def async_select_option(self, option: str) -> None:
        await self.hub.async_set_plate(PLATE_OPTIONS.index(option) + 1)


class RingerModeSelect(PolarDeviceEntity, SelectEntity):
    """NORMAL rings for the whole duration, SMART stops when the pet arrives."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = RINGER_OPTIONS

    @property
    def current_option(self) -> str | None:
        value = self.s.get("ringerMode")
        return value.lower() if isinstance(value, str) and value.lower() in RINGER_OPTIONS else None

    async def async_select_option(self, option: str) -> None:
        await self.hub.async_set_attr(ringerMode=option.upper())


class WindowModeSelect(PolarDeviceEntity, SelectEntity):
    """always = AgingType 1, schedule = AgingType 2 (only inside the time window)."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = MODE_OPTIONS

    def __init__(self, hub, key, title, kind) -> None:
        super().__init__(hub, key, title)
        self._kind = kind
        self._aging = p.WINDOWS[kind][1]

    @property
    def current_option(self) -> str | None:
        value = self.s.get(self._aging)
        if value == p.AGING_WINDOW:
            return "schedule"
        if value == p.AGING_ALWAYS:
            return "always"
        return None

    async def async_select_option(self, option: str) -> None:
        mode = p.AGING_WINDOW if option == "schedule" else p.AGING_ALWAYS
        await self.hub.async_set_window(self._kind, mode=mode)
