"""Buttons: bell, refresh, reboot, Wi-Fi reconnect, fault acknowledgement, factory reset."""
from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import protocol as p
from .entity import PolarDeviceEntity

DIAG = EntityCategory.DIAGNOSTIC


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    t = entry.title
    entities: list = [
        BellButton(hub, "bell", t),
        RefreshButton(hub, "refresh", t),
        RebootButton(hub, "reboot", t),
        WifiReconnectButton(hub, "wifi_reconnect", t),
        FactoryResetButton(hub, "factory_reset", t),
    ]
    entities += [ResumeButton(hub, f"resume_{kind}", t, kind) for kind in p.RESUME_EVENTS]
    async_add_entities(entities)


class BellButton(PolarDeviceEntity, ButtonEntity):
    async def async_press(self) -> None:
        await self.hub.async_bell()


class RefreshButton(PolarDeviceEntity, ButtonEntity):
    _attr_entity_category = DIAG

    async def async_press(self) -> None:
        await self.hub.async_refresh()


class RebootButton(PolarDeviceEntity, ButtonEntity):
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = DIAG

    async def async_press(self) -> None:
        await self.hub.async_reboot()


class WifiReconnectButton(PolarDeviceEntity, ButtonEntity):
    _attr_entity_category = DIAG

    async def async_press(self) -> None:
        await self.hub.async_wifi_reconnect()


class ResumeButton(PolarDeviceEntity, ButtonEntity):
    """Acknowledge one fault type (DEVICE_RESUME_SERVICE)."""

    _attr_entity_category = DIAG

    def __init__(self, hub, key, title, kind) -> None:
        super().__init__(hub, key, title)
        self._kind = kind

    async def async_press(self) -> None:
        await self.hub.async_resume(self._kind)


class FactoryResetButton(PolarDeviceEntity, ButtonEntity):
    """RESTORE: erases settings, statistics and plans. Disabled by default."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    async def async_press(self) -> None:
        await self.hub.async_factory_reset()
