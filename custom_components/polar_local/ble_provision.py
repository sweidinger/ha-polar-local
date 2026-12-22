"""Provision a Polar over Bluetooth: Wi-Fi plus broker address, no Petlibro app needed.

The Polar only advertises its provisioning service while it is unbound (after
UNBIND or a long press of the reset key). The MQTT login is not part of
provisioning: the device keeps using its own login, so the broker needs it.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import protocol as p

_LOGGER = logging.getLogger(__name__)

WIFI_ANSWER_TIMEOUT = 120   # the device retries the Wi-Fi join several times
MQTT_ANSWER_TIMEOUT = 60


class ProvisionError(HomeAssistantError):
    """Provisioning failed; the message is meant for the user."""


@dataclass
class ProvisionResult:
    address: str
    mac: str | None
    rssi: int | None
    source: str | None
    wifi_status: int
    mqtt_status: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "address": self.address, "mac": self.mac, "rssi": self.rssi,
            "proxy": self.source, "wifi_status": self.wifi_status,
            "mqtt_status": self.mqtt_status,
        }


def _is_polar(info: Any, mac: str | None) -> bool:
    if p.BLE_SERVICE_UUID not in info.service_uuids and info.name != p.BLE_NAME:
        return False
    if mac is None:
        return True
    return p.ble_mac_from_manufacturer(info.manufacturer_data) == mac


async def async_find_polar(hass: HomeAssistant, mac: str | None, timeout: float) -> Any:
    """Wait for a connectable Polar in provisioning mode (optionally with a given Wi-Fi MAC)."""
    from homeassistant.components import bluetooth

    for info in bluetooth.async_discovered_service_info(hass, connectable=True):
        if _is_polar(info, mac):
            return info
    try:
        return await bluetooth.async_process_advertisements(
            hass, lambda info: _is_polar(info, mac),
            {"service_uuid": p.BLE_SERVICE_UUID, "connectable": True},
            bluetooth.BluetoothScanningMode.ACTIVE, timeout)
    except asyncio.TimeoutError as err:
        raise ProvisionError(
            f"Kein Polar im Einrichtungsmodus gefunden (nach {timeout:.0f} s). Er muss ungebunden "
            "sein (weiß blinkend) und ein Bluetooth-Proxy mit aktiven Verbindungen in Reichweite."
        ) from err


async def _await_answer(queue: asyncio.Queue[bytes], ftype: int, seq: int, timeout: float) -> int:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise ProvisionError(f"Keine Antwort vom Polar (Typ {ftype}) nach {timeout:.0f} s")
        try:
            data = await asyncio.wait_for(queue.get(), remaining)
        except asyncio.TimeoutError:
            continue
        answer = p.ble_parse_answer(data)
        _LOGGER.debug("BLE <- %s -> %s", data.hex(" "), answer)
        if answer and answer[0] == ftype and answer[1] == seq:
            return answer[2]


async def async_provision(
    hass: HomeAssistant, *, ssid: str, psk: str, host: str, port: int,
    user_id: str, mac: str | None = None, find_timeout: float = 120,
) -> ProvisionResult:
    """Send Wi-Fi and broker to a Polar in provisioning mode and wait for both answers."""
    from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
    from homeassistant.components import bluetooth

    wifi_frame = p.ble_wifi_frame(1, ssid, psk)
    broker_frame = p.ble_broker_frame(2, host, port, user_id)

    info = await async_find_polar(hass, mac, find_timeout)
    found_mac = p.ble_mac_from_manufacturer(info.manufacturer_data)
    _LOGGER.info("Polar im Einrichtungsmodus gefunden: %s (MAC %s, RSSI %s, über %s)",
                 info.address, found_mac, info.rssi, info.source)
    device = bluetooth.async_ble_device_from_address(hass, info.address, connectable=True)
    if device is None:
        raise ProvisionError("Polar gefunden, aber kein Proxy kann eine Verbindung aufbauen")

    queue: asyncio.Queue[bytes] = asyncio.Queue()
    client = await establish_connection(BleakClientWithServiceCache, device, "Polar", max_attempts=4)
    try:
        await client.start_notify(p.BLE_CHAR_NOTIFY, lambda _c, data: queue.put_nowait(bytes(data)))

        _LOGGER.debug("BLE -> WLAN-Rahmen (%d Byte)", len(wifi_frame))
        await client.write_gatt_char(p.BLE_CHAR_WRITE, wifi_frame, response=True)
        wifi_status = await _await_answer(queue, p.BLE_TYPE_WIFI, 1, WIFI_ANSWER_TIMEOUT)
        if wifi_status != 0:
            text = p.BLE_WIFI_ERRORS.get(wifi_status, f"Code {wifi_status}")
            raise ProvisionError(f"Polar konnte sich nicht mit dem WLAN verbinden: {text}")

        _LOGGER.debug("BLE -> Broker-Rahmen %s:%s", host, port)
        await client.write_gatt_char(p.BLE_CHAR_WRITE, broker_frame, response=True)
        mqtt_status = await _await_answer(queue, p.BLE_TYPE_BROKER, 2, MQTT_ANSWER_TIMEOUT)
        if mqtt_status != p.BLE_MQTT_OK:
            raise ProvisionError(
                f"Polar ist im WLAN, erreicht den Broker {host}:{port} aber nicht "
                f"(Status {mqtt_status}). Stimmen Adresse und MQTT-Login in Mosquitto?")
    finally:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001 - disconnect errors do not matter here
            pass
    return ProvisionResult(info.address, found_mac, info.rssi, info.source, wifi_status, mqtt_status)
