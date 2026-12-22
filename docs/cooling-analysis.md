# Cooling in the Polar (AF109) — static analysis of firmware 3.0.14 / 3.0.18

This replaces an earlier, partly wrong version of this note (it described an "enable flag
with four writers"; the real logic is a plain thermostat). Analysis of a full flash dump
(ESP32-C3, ESP-IDF 4.4.6, unencrypted, no secure boot), disassembled with Capstone and
partly emulated with Unicorn. Addresses are from the 3.0.18 image; 3.0.14 is
instruction-identical in all 29 cooling functions (addresses shifted by −0xA8).

## `coolSwitch` and friends are stored, never used

`ATTR_SET_SERVICE` (handler `0x4201A380`) parses `coolSwitch`, `coolAgingType`,
`coolStartTimeUtc`, `coolEndTimeUtc` and `coolTimes` and stores them in the NVS blob
`dev.attr_info` (offsets `0x34` switch, `0x35` aging type, `0x36–0x39` window, `0x3A` u16
`coolTimes`). `coolTimes` and the window are only stored when all three are sent. None of
the 12 readers of `dev.attr_info` reads `0x34–0x3A`; the cooling module only reads the stored
error status at `0x57/0x58`. They are not reported back either. That is why sending
`coolSwitch: false` has no effect on stock firmware.

## The cooling controller

State struct at `0x3FC9A7D8`: `+0x00` state (`1` init, `2` cooling, `3` stopped, `4` error),
`+0x08` temperature (float), `+0x0C` lid state, `+0x14` start time of the current run,
`+0x18` "feeding within 30 min" (thaw window).

Periodic task `0x420170F4` → tick `0x42016DA8`:

1. Not bound (byte `0x3FC9ADB0` = 0) → cooling off, end of tick (`0x42016D08`).
2. On battery → cooling off, end of tick.
3. Probe or cooling fault flag set → cooling forced on (thermostat bypassed).
4. Thaw before a meal: the plate is rotated to the front (`0x42016460`).
5. **Thermostat on** (`0x42016B82`): temperature **> 13.0 °C**, lid not moving/open, no thaw
   window → `cooling_start` (state 2, `PTC_EN` high).
6. **Thermostat off** (`0x42016D64`): cooling and temperature **< 12.0 °C** → `cooling_stop`.
7. Rotation: after 1800 s of continuous cooling (3600 s in night mode) the plate is rotated
   one position ("cooling timeout rotation"), skipped during feeding, thaw and pending plans.

`PTC_EN` is pin 12 of the AW9523B I²C port expander and is only written by this module.
The internal events `0x4401001E/1F` are compared but never raised.

## Other commands checked

* `DEVICE_CONFIG_SYNC` (`0x42019262`) parses `mqttAddr` (array of `{host, port}` or string)
  and `httpsAddr`, **only logs them** and replies. Nothing is stored, so it cannot move the
  device to another broker.
* `DEVICE_FUNCTION_TEST_SERVICE` (`0x42018B94`) supports only `action: "AUDIO"`.
* `DEVICE_START_EVENT` reports `softwareVersion` from a hard-coded string (`0x3C128EB8`), not
  from the app descriptor.
* `OTA_UPGRADE` needs `url`, `upgradeType`, `targetSoftwareVersion` (or `version`); `md5`,
  `sha256` and `signatureType` are ignored, plain HTTP works, the image's app version must
  differ from the running one ("image header verification failed" otherwise). No rollback.

## Patched firmware (not distributed)

A small patch on top of 3.0.18 (`3.0.21` on the author's device) makes cooling controllable;
the image is not published because it contains PETLIBRO's model-wide credential strings.
What it changes:

* In the tick, the binding check is wrapped: when `coolSwitch == 0` **and**
  `coolAgingType != 0`, running cooling is stopped and the tick ends (as if unbound).
  Unset values (0/0, the factory state) keep the original behaviour.
* The two thermostat thresholds come from the set point: on above it, off 1.0 °C below.
  Unset/invalid → 13.0/12.0 °C. Since 3.0.21 it is written with its own `ATTR_SET_SERVICE` key
  `coolTarget` (°C, 0.5 steps, 2–20, `0` = original); a hook just before `dev.attr_info` is
  written back stores it in the unused `coolTimes` slot (tenths of °C). 3.0.20 used `coolTimes`
  directly (sent together with both `cool*TimeUtc` fields).
* `HEARTBEAT` carries `cooling` (bool, state = 2), `coolState` (0–4), `coolSwitch`
  (effective, bool) and `coolTarget` (°C).

The integration exposes these as *Cooling*, *Cooling set point*, *Cooling running* and
*Cooling state*; on stock firmware they stay unavailable.
