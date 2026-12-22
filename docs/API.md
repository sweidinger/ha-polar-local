# PETLIBRO Polar (PLAF109) – MQTT protocol

Reverse engineered from

* **3.0.14** – full captures of the Petlibro cloud talking to a real device (hardware 5.2.0), and
* **3.0.18** – the same captures after the update, plus the strings in the OTA image
  (`PLAF109_OTA_030018.bin`, ESP-IDF v4.4.6, ESP32-C3, built 21 Sep 2026, not encrypted).

Column **3.0.14 / 3.0.18** in the tables:
✅ seen on the wire / tested, 🔎 only present in the firmware image (untested),
❌ accepted but without effect, – not present.
Firmware 3.0.14 was never available as a file, so “🔎 only in 3.0.18” means *not observed
with 3.0.14* – it may or may not exist there.

## Transport

| | |
|---|---|
| Broker | `mqtt.us.petlibro.com:1883`, **plain MQTT 3.1.1, no TLS** (EU accounts may use another host) |
| Client id | serial number (e.g. `AF05XXXXXXXXXXXXQ`) |
| Login | per-device username + password (sent in clear text in CONNECT) |
| Keep-alive | 60 s |
| Subscriptions | `dl/PLAF109/<SN>/device/+/sub`, `dl/PLAF109/device/broadcast/sub` |

The broker address is stored in the device (NVS, list with backup addresses, scheme `mqtt://`
or `mqtts://`). There is no hard-coded Petlibro host in 3.0.18, so a DNS override for
`mqtt.us.petlibro.com` is enough to move the device to another broker.
`DEVICE_CONFIG_SYNC` does **not** change it: 3.0.18 only logs the addresses it receives.

### Topics

`dl/PLAF109/<SN>/device/<kind>/post` = device → cloud, `.../<kind>/sub` = cloud → device.

| kind | used for |
|---|---|
| `heart` | `HEARTBEAT` every 60 s |
| `ntp` | time request / answer |
| `event` | events (feeding steps, pet detection, attribute pushes, start) |
| `service` | commands and their replies |
| `config` | replies to `ATTR_SET_SERVICE` / `DEVICE_CONFIG_SYNC` |
| `ota` | firmware update command, progress, result |
| `system` | `BINDING` request after a reset / lost binding; answered on `system/sub` (see [Binding](#binding)) |
| `broadcast` | present in 3.0.18, not observed |

### Rules a local “cloud” must follow

1. **NTP:** answer every `ntp/post` (see below). Without it the device has no time and plans
   do not run. **Never** send `code: 2030` – 3.0.18 unbinds itself on that code
   (and stops cooling, see [Binding](#binding)).
2. **Event echo:** confirm `DEVICE_START_EVENT`, `ATTR_PUSH_EVENT`, `GET_FEEDING_PLAN_EVENT`
   and `WET_GRAIN_OUTPUT_EVENT` on `event/sub` with
   `{"cmd": <same>, "ts", "msgId": <same>, "code": 0, "linkId": <new>}`.
   For `WET_GRAIN_OUTPUT_EVENT` drop `msgId` and add `execStep`.
3. **Never answer** `service/post`, `config/post`, `heart/post` – the device would execute
   the echo again.
4. After `DEVICE_START_EVENT` the cloud sends `ATTR_SET_SERVICE {"irSensorIdenTimeout": 2}`
   and `GET_SOME_ATTR_SERVICE`.

Every command carries `cmd`, `ts` (epoch ms), `msgId` and `linkId` (random 32-hex strings).
The device replies on `service/post` (or `config/post`) with the same `msgId` and `code: 0`.

## Device → cloud

| cmd | topic | content | 3.0.14 | 3.0.18 |
|---|---|---|---|---|
| `HEARTBEAT` | heart | `rssi`, `wifiType` (always 1), `count` (heartbeats since boot), `temperature` (°C, compartment NTC); patched firmware adds `cooling`, `coolState`, `coolSwitch`, `coolTarget` | ✅ | ✅ |
| `BINDING` | system | `msgId`, `publicKey` – repeated every ~3 min until answered with `{"cmd":"BINDING","msgId":<same>,"code":0}` | – | ✅ |
| `NTP` | ntp | `ts` (device clock), `msgId` | ✅ | ✅ |
| `DEVICE_START_EVENT` | event | `pid`, `mac`, `hardwareVersion`, `softwareVersion` | ✅ | ✅ |
| `ATTR_PUSH_EVENT` | event | full settings after start (see [Settings](#settings)); later only changed keys, e.g. `platePosition` + `foodGratingSwitch`, `lightSwitch` + `lightAgingType`, or empty `{}` as receipt of an `ATTR_SET_SERVICE` | ✅ | ✅ |
| `ATTR_PUSH_EVENT` | service | reply to `GET_SOME_ATTR_SERVICE`: `zeroState` (`PROCESSING` → `SUCCESS` = plate homing done) | ✅ | ✅ |
| `WET_GRAIN_OUTPUT_EVENT` | event | `planId`, `plate`, `execStep`, `finished`, `execTime` | ✅ | ✅ |
| `WET_GRAIN_MULTI_EVENT` | event | `eventCode` (+ `planId`, `plate`), see [Event codes](#event-codes) | ✅ | ✅ |
| `PET_DETECT_EVENT` | event | `type`: `NEAR` / `LEAVE` (IR sensor at the bowl, ~5 s resolution) | ✅ | ✅ |
| `DIAG_LOG_REPORT_EVENT` | event | `log`: Wi-Fi/DHCP/MQTT diagnostics (`TYPE`, `STG`, `ERR`, …) recorded in NVS while the connection failed, sent after reconnecting (first and last record). Offline for more than 2 min, the device also opens BLE for diagnostics | ✅ | ✅ |
| `OTA_UPGRADE` | ota | receipt `code: 0` | – | ✅ |
| `OTA_PROGRESS` | ota | `progress` 0–100 (about 2.5 min for 1.5 MB) | ✅* | ✅ |
| `OTA_INFORM` | ota | `state: 1` = image written, rebooting; `state: 2` + `errorMsg` = failed | ✅* | ✅ |

\* sent by 3.0.14 while it installed 3.0.18.

`DEVICE_CANNOT_ROTATE_EVENT` and `SNOWFLAKE_ERROR_EVENT` are **not** messages from the device: they
are values of `DEVICE_RESUME_SERVICE.event`. `DEVICE_RESUME_EVENT` is firmware-internal. Faults are
reported with `WET_GRAIN_MULTI_EVENT` codes (below).

### Feeding steps (`execStep`)

| step | meaning |
|---|---|
| `GRAIN_THAW` | 30 min before a plan: cooling pauses for the plate, the plate is rotated to the front |
| `GRAIN_START` | plan time reached |
| `OPEN_DOOR` | lid open (≈ 4 s after `GRAIN_START`) |
| `CLOSE_DOOR` | lid closed |
| `GRAIN_END` | plan finished (`finished: true`) |

### Event codes

`WET_GRAIN_MULTI_EVENT.eventCode`, taken from all call sites in 3.0.18 and the log text next
to each (✅ = also observed on the wire). Several codes can belong to one situation.

| code | meaning |
|---|---|
| 1000 | plate light barrier (IR) read failed |
| 1001 | power was off for more than 8 h (fault, acknowledge with `POWER_OFF_OVER_8H`) |
| 1002, 1005, 1006 | feeding plans could not be stored in NVS |
| 1003 | lid stuck, plan finished |
| 1004 | plate motor stuck (fault) |
| 1007 | pet at the bowl too long – lid closed by force |
| 1008 ✅ | plan ended but a pet is at the bowl – closing postponed (also raised by anti-pinch) |
| 1009 ✅ | postponed plan finished after the pet left |
| 1011 ✅ | lid closed / door obstacle cleared (always together with 1022) |
| 1013 | lid motor failure (current too low) |
| 1014 | lid light barrier (IR) read failed |
| 1015 | temperature probe abnormal (fault) – cleared by 1030 |
| 1017 | plate motor failure (current too low) |
| 1018 | cooling abnormal: temperature did not drop in any cooling period (fault) – cleared by 1031 |
| 1020 | plate motor fault acknowledged |
| 1021 | cooling fault acknowledged manually (`DEVICE_RESUME` with `SNOWFLAKE_ERROR_EVENT`) – clears the cooling fault |
| 1022 ✅ | lid fault cleared – always sent together with 1011 (lid closed, or lid obstacle fault acknowledged) |
| 1023 | power back after more than 8 h |
| 1024 | power back after less than 8 h |
| 1025 | switched to battery power; the device starts its 8 h power-off timer |
| 1026 | lid motor stuck (fault) |
| 1027 | `DOOR_STUCK_CLOSE_DOOR_WITH_PLAN_FEED` |
| 1028 | IR sensor triggered continuously |
| 1029 | IR fault during a plan restored (pet left) |
| 1030 | temperature probe back to normal |
| 1031 | cooling back to normal |

## Cloud → device

| cmd | topic | fields | 3.0.14 | 3.0.18 |
|---|---|---|---|---|
| `NTP` | ntp | `code: 0`, `calibrationTag: true`, `timezoneOffsetSeconds`, `nextDSTOffsetSeconds`, `nextDSTTransitionTs`, `secondNextDSTOffsetSeconds`, `secondNextDSTTransitionTs`, `timezone` (hours) | ✅ | ✅ |
| `WET_GRAIN_FEEDING_PLAN_SERVICE` | service | `plans: [...]`, see [Plans](#plans). The app first sends `plans: []` (clears everything), then the full list | ✅ | ✅ |
| `WET_FOOD_FEED_STOP_SERVICE` | service | `planId` of the running plan – closes the lid | ✅ | ✅ |
| `WET_FOOD_FEED_NOW_SERVICE` | service | immediate feed (`planId`, `feedingDuration`, `needThaw`) | – | 🔎 |
| `SET_PLATE_POS_SERVICE` | service | `platePosition` 1–3 (refused while a pet is detected) | ✅ | ✅ |
| `DEVICE_FUNCTION_TEST_SERVICE` | service | `action: "AUDIO"` – plays the bell (only `AUDIO` supported) | ✅ | ✅ |
| `ATTR_SET_SERVICE` | service | any of the [settings](#settings) | ✅ | ✅ |
| `GET_SOME_ATTR_SERVICE` | service | `attrKeys` – in practice only answers `zeroState` | ✅ | ✅ |
| `DEVICE_CONFIG_SYNC` | service | `mqttAddr: [{host, port}]`, `httpsAddr` – only logged and acknowledged, nothing is stored | ✅ | ✅ |
| `OTA_UPGRADE` | **ota** | `url`, `upgradeType: 1`, `targetSoftwareVersion` (or `version`); the cloud also sends `md5`, `sha256`, `signatureType`, which 3.0.18 ignores | ✅ | ✅ |
| `DEVICE_RESUME_SERVICE` | service | `event`: `CAT_ANTI_PINCH`, `POWER_OFF_OVER_8H`, `BIN_DOOR_MOTOR_STALLED`, `DEVICE_CANNOT_ROTATE_EVENT` (plate motor) or `SNOWFLAKE_ERROR_EVENT` (cooling) – acknowledges that fault | – | ✅ |
| `DEVICE_REBOOT` | service | reply `code: 0`, reboot after 1 s | – | 🔎 |
| `WIFI_RECONNECT_SERVICE` | service | reconnect Wi-Fi | – | 🔎 |
| `WIFI_CHANGE_SERVICE` | service | `wifiSsid`, `password` – a wrong password needs a new app setup | – | 🔎 |
| `RESTORE` | service | erases settings (`param.devcfg`), statistics and plans, stops feeding, re-reports open faults; the binding stays | – | 🔎 |
| `SERVER_CONFIG_PUSH` | service | only `temperatureCheckSwitch` | – | 🔎 |
| `UNBIND` | service | unbinds – cooling stops until bound again; resets the settings to firmware defaults; opens setup mode (AP + Bluetooth) | ✅ | ✅ |

### Plans

```json
{"planId": 70123456, "executionTime": "06:00", "executionDay": "2026-10-31",
 "plate": 1, "feedingDuration": 30}
```

* `executionTime` / `executionDay`: **UTC**. A plan runs once.
* `feedingDuration`: minutes the lid stays open. If a pet is at the bowl at the end, the lid
  stays open until it leaves (event 1008) and closes `closeDoorTime` seconds later.
* `feedNowState: true` (with `planId` 666666666 in the app) opens immediately.
* Optional in 3.0.18 🔎: `needThaw` (bool, rotate/thaw 30 min before), `enableAudio`,
  `audioTimes` (per plan) and `optCode` (`PLATE_POSTPONE`, top level of the command).
* The device answers with `plans: [{"planId", "syncTime": 0}]`.

### Settings

Reported in the `ATTR_PUSH_EVENT` after start, written with `ATTR_SET_SERVICE`.

**Time windows** (LED `lighting*`, sound `sound*`): `*AgingType` `1` = always, `2` = only
between `*StartTimeUtc` and `*EndTimeUtc` (UTC `"HH:MM"`, start inclusive, end exclusive, may
wrap midnight), any other value = never. Start and end are only stored when both are sent;
`*Times` is the window length in minutes and is not used by the device logic. Because the
window is stored in UTC it moves by one hour (local time) at a DST change.

`irSensorIdenTimeout` (sent by the cloud after every start) does not exist in 3.0.14 or 3.0.18 –
the device ignores it. `powerMode` is stored and reported back but not used by any logic.

| key | values / unit | 3.0.14 | 3.0.18 | note |
|---|---|---|---|---|
| `lightSwitch` (+`lightAgingType`) | bool | ✅ | ✅ | indicator LED |
| `soundSwitch` (+`soundAgingType`) | bool | ✅ | ✅ | |
| `volume` | 0–100 | ✅ | ✅ | |
| `closeDoorTime` | s | ✅ | ✅ | lid closes this long after the pet left (verified: 30 → 32 s) |
| `irSensorIdenTimeout` | s | ❌ | ❌ | sent by the cloud after every start (2); neither 3.0.14 nor 3.0.18 knows the key |
| `ringerMode` | `SMART` | ✅ | ✅ | smart ringer stops when a pet is detected |
| `ringerInterval`, `ringerDuration` | min | ✅ | ✅ | |
| `temperatureCheckSwitch` | bool | ✅ | ✅ | default 1. Only decides whether probe and cooling faults turn the status LED red; with 0 only lid/plate/homing faults do. No effect on cooling itself |
| `doorCheckSignalTime`, `doorNotcheckSignalTime` | s | ✅ | ✅ | defaults 4 / 2 (0 = default). While the lid closes, the IR sensor is watched for the first `doorCheckSignalTime` seconds (obstacle → lid reopens); then the lid runs `doorNotcheckSignalTime` seconds without IR check. The sum is the time limit for the movement |
| `doorStuckCurrent`, `plateStuckCurrent` | mA | ✅ | ✅ | **anti-pinch thresholds – change only if you know why** |
| `coolSwitch` (+`coolAgingType`, `coolStartTimeUtc`, `coolEndTimeUtc`, `coolTimes`) | bool | ❌ | ❌ | meant like the LED/sound window (`coolTimes` = window length in minutes) but stored and never read on stock firmware ([cooling-analysis.md](cooling-analysis.md)); the patched firmware uses `coolSwitch`+`coolAgingType` to switch cooling; set point see `coolTarget` |
| `coolTarget` | °C (0.5 steps, 2–20; 0 = original 13/12 °C) | – | – | patched firmware ≥ 3.0.21 only; stored in the `coolTimes` slot (0.1 °C) |
| `enableSound` | read-only | ✅ | ✅ | copy of `soundSwitch`, updated with it |
| `enableLight` | read-only | ✅ | ✅ | set to 1 when the settings are first created, never changed afterwards |
| `autoThreshold` | read-only | ✅ | ✅ | reported only, no key to set it, read by no logic |
| `foodGratingSwitch` | read-only | ✅ | ✅ | always `true`, sent together with `platePosition` after a plate move |
| `powerType`, `electricQuantity` | read-only | ✅ | ✅ | `powerType` 1 = mains, 2 = battery; `electricQuantity` = AA battery level (meaningless without batteries) |
| `powerMode` | number | ✅ | ✅ | accepted by `ATTR_SET_SERVICE` and stored (byte), read by no logic. The full attribute report returns the stored value, the power report (at start and on every mains/battery change) always sends 0 |
| `wifiSsid` | read-only | ✅ | ✅ | |

## Behaviour worth knowing

* **Cooling is a thermostat:** on above 13.0 °C, off below 12.0 °C (compartment probe), not
  while the lid moves and not in the 30 min thaw window before a meal.
* **Rotation while cooling:** the plates are rotated one position about every 30 min
  (“cooling timeout rotation”), paused during thaw/feeding and while plans are pending.
  3.0.18 fixes an occasional *continuous* rotation.
* **Binding:** the device stores whether it is bound to an account. Unbound (reset key long
  press, `UNBIND`, or NTP reply `code: 2030`) → it stops cooling and blinks white.
  It also stops cooling on battery power.
* **Plans live on the device** (NVS) and run without any broker connection.
* **`coolSwitch` is inert on stock firmware** – stored, never read; see
  [cooling-analysis.md](cooling-analysis.md), which also describes the patched firmware.

## Bluetooth provisioning

The app provisions the Polar over a plain GATT service – no pairing, no encryption. Two
requests (Wi-Fi, then broker + user id) each get an 8-byte answer. The MQTT login is **not**
part of provisioning: the device keeps using its existing login, so the broker still needs the
captured credentials. Format verified by running the firmware's own decoder and parsers in an
emulator (11/11 test frames).

| item | value |
|---|---|
| device name | `PLAF109` |
| advertising | flags 0x05, 16-bit service UUID `0xFFEE`, service data `0xFFEE` + 1 status byte (0 while provisioning), manufacturer data = MAC (6 bytes) |
| service | `0xFFEE` (primary) |
| characteristic `0xFFE1` | write – requests to the device, up to 200 bytes (long writes are reassembled) |
| characteristic `0xFFE2` | read (4 random bytes) + notify – answers from the device |

**Frame** (both directions):

| byte | content |
|---|---|
| 0–1 | magic `0x44 0x4C` ("DL") |
| 2 | type: 1 = Wi-Fi, 2 = broker, 3 = both (AP mode only) |
| 3 | checksum flag: 0 = none, 1 = CRC follows |
| 4 | sequence number (echoed in the answer) |
| 5 | payload length N |
| 6 … 5+N | payload |
| then | if flag 1: CRC-16/MODBUS over sequence, length and payload, low byte first |
| last | `0xFF` |

Payload = strings, each preceded by a length byte:

* **type 1 (Wi-Fi):** SSID (≤ 32 bytes), password (≤ 64)
* **type 2 (broker):** `host:port` (≤ 32; port defaults to 1883), user id (≤ 64; parsed as a
  number and sent as `memberId` in `BINDING`)
* **type 3 (AP mode):** SSID, password, `host:port`, user id

Sequence:

1. Connect to `PLAF109`, enable notifications on `0xFFE2`.
2. Write a type 1 frame to `0xFFE1`. The Polar joins the Wi-Fi and answers with type 1:
   `0` = connected, an error code (table below) or `0xFF` = timeout after all retries.
3. Write a type 2 frame (only accepted once Wi-Fi is up). The Polar connects to `tcp://host:port`
   (client id = serial number, keepalive 60 s) and answers with type 2: `1` = connected,
   `0xFF` = failed.
4. It subscribes to `dl/PLAF109/<SN>/device/+/sub` and the broadcast topic, leaves provisioning
   mode and sends `BINDING` with `memberId` = user id (answered by this integration).

Answer frame: `44 4C <type> 00 <seq> 01 <status> FF`. Pointing a Polar straight at Home
Assistant this way needs no DNS override.

**Entering setup mode:** `UNBIND` (or a long press on the reset key) puts the device into
setup state: AP, UDP server and Bluetooth advertising start together, while the old MQTT
connection stays up and the device keeps sending `BINDING`. As long as that request is not
answered, provisioning stays open. `UNBIND` also resets the settings to firmware defaults
(observed on 3.0.21: volume 100, ringer interval 0, ringer duration 10, ringer mode NORMAL,
`temperatureCheckSwitch` off, LED/sound windows 08:00–20:00 UTC, cooling set point back to
13 °C; `coolSwitch` stays on). Plans were empty in the test. `RESTORE` is not a substitute: it
erases settings and statistics but keeps Wi-Fi, broker and binding and does not open
setup mode.

**Tested** (22.12.2026, firmware 3.0.21, ESP32 Bluetooth proxy at −82 dBm): `UNBIND` →
device restarts in setup mode → Wi-Fi answer 0 → broker answer 1 → held `BINDING` answered →
NTP, `DEVICE_START_EVENT`, heartbeat, cooling running. About 30 s in total.

| Wi-Fi error code | ESP-IDF disconnect reasons |
|---|---|
| 2 | 10, 11 |
| 4 | 2, 3 |
| 5 | 4 |
| 6 | 13–17, 204 (handshake timeout – usually a wrong password) |
| 7 | 7, 8, 203 |
| 8 | 6, 9, 23, 24 |
| 9 | 201 (network not found) |
| 10 | 18–22, 49 (unsupported security) |
| 12 | 202 (authentication failed) |
| 15 | 205 (connection failed) |
| 17 | 5 (too many stations) |
| 18 | 12, 207 |
| 19 | 200, 206 |
| 22 | anything else |

With several collected disconnect reasons the Polar sends the one with the highest priority.

**AP mode fallback:** without a valid setup (nothing in NVS, or Wi-Fi failure without backup)
the Polar opens the access point `PL-AF109-XXXX` (last two MAC bytes) and listens on UDP port
17484 for a type 3 frame with all four fields. The CRC on this path uses a table that differs
from the standard one in 63 entries – send checksum flag 0 to skip it.

## Firmware update

The cloud sends `OTA_UPGRADE` on `.../device/ota/sub`. The device downloads the image itself
(needs internet), reports `OTA_PROGRESS`, `OTA_INFORM {"state": 1}`, reboots and reconnects
with the new `softwareVersion`. Only the ESP image header/hash is validated
(no signature check in 3.0.18, no secure boot or flash encryption on the tested device).
`md5`/`sha256`/`signatureType` are ignored, plain HTTP URLs work, and an image whose app
version equals the running one is refused ("image header verification failed").

Known images:

| version | url | md5 |
|---|---|---|
| 3.0.18 | `https://oss.us.petlibro.com/dlcloud/platform/device_package/PLAF109/030018.bin/2026-09-24/03:01:07/PLAF109_OTA_030018.bin` | `e99a8419a94ddb510ff316ec3de3f1b2` |
