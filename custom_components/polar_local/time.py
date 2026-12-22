"""Time entities: start/end of the LED and sound schedule (shown in local time)."""
from __future__ import annotations

from datetime import time as dtime

from homeassistant.components.time import TimeEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as p
from .entity import PolarDeviceEntity


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    t = entry.title
    async_add_entities([
        WindowTime(hub, f"{kind}_{edge}", t, kind, edge)
        for kind in p.WINDOWS for edge in ("start", "end")
    ])


class WindowTime(PolarDeviceEntity, TimeEntity):
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, hub, key, title, kind, edge) -> None:
        super().__init__(hub, key, title)
        self._kind = kind
        self._edge = edge
        self._field = p.WINDOWS[kind][2 if edge == "start" else 3]

    @property
    def native_value(self) -> dtime | None:
        return p.utc_hhmm_to_local(self.s.get(self._field), self.hub.tz)

    async def async_set_value(self, value: dtime) -> None:
        await self.hub.async_set_window(self._kind, **{self._edge: value})
