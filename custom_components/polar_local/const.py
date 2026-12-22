"""Constants for PETLIBRO Polar (local)."""
from __future__ import annotations

DOMAIN = "polar_local"
MANUFACTURER = "PETLIBRO"
MODEL_NAME = "Polar Wet Food Feeder"

CONF_SERIAL = "serial"

SIGNAL_UPDATE = f"{DOMAIN}_update_{{}}"

DEFAULT_MAX_OPEN = 45          # minutes the "lid" switch keeps the lid open
DEFAULT_IR_TIMEOUT = 2         # the cloud sends irSensorIdenTimeout=2 after every start
HEARTBEAT_TIMEOUT = 150        # seconds without heartbeat -> offline (device sends every 60 s)

PLATE_OPTIONS = ["plate_1", "plate_2", "plate_3"]

# Heartbeat fields of the patched firmware (>= 3.0.20) -> hub state keys.
HEARTBEAT_COOL_FIELDS = {
    "cooling": "cooling", "coolState": "cool_state",
    "coolSwitch": "cool_switch", "coolTarget": "cool_target",
}
COOL_STATES = {0: "starting", 1: "idle", 2: "cooling", 3: "stopped", 4: "error"}

# Settings written with ATTR_SET_SERVICE and reported in the start ATTR_PUSH_EVENT.
SETTING_KEYS = {
    "volume", "soundSwitch", "closeDoorTime", "ringerInterval", "ringerDuration",
    "ringerMode", "doorStuckCurrent", "plateStuckCurrent", "doorCheckSignalTime",
    "doorNotcheckSignalTime", "temperatureCheckSwitch", "lightSwitch",
    "enableLight", "enableSound", "powerType", "powerMode",
    "lightAgingType", "lightingStartTimeUtc", "lightingEndTimeUtc", "lightingTimes",
    "soundAgingType", "soundStartTimeUtc", "soundEndTimeUtc", "soundTimes",
    "electricQuantity", "wifiSsid", "autoThreshold", "foodGratingSwitch",
}

# Subset of SETTING_KEYS the device accepts in ATTR_SET_SERVICE (attribute enum of 3.0.18).
# UNBIND resets all of them to firmware defaults, so Bluetooth provisioning restores them.
WRITABLE_SETTING_KEYS = (
    "volume", "soundSwitch", "closeDoorTime", "ringerInterval", "ringerDuration",
    "ringerMode", "doorStuckCurrent", "plateStuckCurrent", "doorCheckSignalTime",
    "doorNotcheckSignalTime", "temperatureCheckSwitch", "lightSwitch",
    "lightAgingType", "lightingStartTimeUtc", "lightingEndTimeUtc", "lightingTimes",
    "soundAgingType", "soundStartTimeUtc", "soundEndTimeUtc", "soundTimes",
)
RESTORE_MAX_AGE = 1800  # s; a snapshot older than this is dropped, not applied

SERVICE_SET_PLANS = "set_plans"
SERVICE_CLEAR_PLANS = "clear_plans"
SERVICE_FEED_NOW = "feed_now"
SERVICE_STOP = "stop_feeding"
SERVICE_SEND_COMMAND = "send_command"
SERVICE_RESUME = "resume_fault"
SERVICE_CHANGE_WIFI = "change_wifi"
SERVICE_FIRMWARE_UPDATE = "firmware_update"
SERVICE_BLE_PROVISION = "ble_provision"
