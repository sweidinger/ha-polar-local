# PETLIBRO Polar (local) for Home Assistant

Run the **PETLIBRO Polar wet food feeder (PLAF109)** completely without the Petlibro cloud.
The Polar connects to Home Assistant's own MQTT broker, and this integration plays the
part of the cloud: it answers time requests, confirms events, writes feeding plans and
exposes everything as Home Assistant entities.

* No cloud account needed after setup, no polling, instant updates (local push)
* Feeding plans written from Home Assistant – the Polar still does its own thaw rotation
* Lid, plate, bell, LED, volume, sound, close delay, ringer, IR timing
* Pet detection at the bowl (IR sensor), temperature, Wi-Fi signal, feeding steps, event codes
* Firmware updates can be triggered locally (see [docs/API.md](docs/API.md#firmware-update))

Tested with firmware **3.0.14** and **3.0.18** (hardware 5.2.0). The full protocol is
documented in **[docs/API.md](docs/API.md)**.

> ⚠️ Unofficial. Not affiliated with PETLIBRO. You redirect a device that feeds an animal –
> test everything while you are at home and keep the bowl empty during experiments.

## How it works

```
Polar ──MQTT 1883──► Mosquitto (Home Assistant app) ◄── this integration
          (DNS: mqtt.us.petlibro.com → Home Assistant)
```

The Polar talks plain, unencrypted MQTT on port 1883 to `mqtt.us.petlibro.com`. A local DNS
record makes that name point to your Home Assistant host. The Polar logs in with its own
MQTT username/password, so the broker needs a login for exactly these credentials.

## Requirements

* Home Assistant with the **MQTT integration** and the **Mosquitto broker** app
  (any broker on port 1883 works)
* A router/DNS server where you can add a host record (UniFi, Pi-hole, AdGuard, OpenWrt, …)
* The Polar's serial number and MQTT credentials – captured once, see step 1
* The Polar must have been set up **once with the Petlibro app**: Wi-Fi and broker address
  are provisioned via Bluetooth during pairing. Afterwards the
  cloud is no longer needed – the configuration survives reboots and firmware updates
  (after a reset or for a Wi-Fi change, `polar_local.ble_provision` replaces the app).

## Setup

### 1. Capture the Polar's MQTT credentials (one time)

The credentials are only visible when the Polar connects. Use the small relay in
[`tools/mqtt_relay.py`](tools/mqtt_relay.py): it listens on 1883, forwards everything to the
real Petlibro broker and writes the login to `credentials.json`.

```bash
# on any Linux host/NAS in your LAN (Docker example)
docker run -d --name petlibro-relay -p 1883:1883 \
  -e UPSTREAM_HOST=<IP of mqtt.us.petlibro.com> \
  -v $PWD/tools/mqtt_relay.py:/relay.py:ro -v $PWD/data:/data \
  python:3-slim python -u /relay.py
```

* Resolve `mqtt.us.petlibro.com` **before** you add the DNS record and put the IP into
  `UPSTREAM_HOST` – otherwise the relay would connect to itself.
* Add a DNS host record `mqtt.us.petlibro.com → <relay host>` that applies to the Polar,
  then power-cycle the Polar. After a few seconds `data/credentials.json` contains
  `client_id` (= serial number), `username` and `password`. The app keeps working meanwhile.
* The relay drops firmware-update and plan commands from the cloud by default
  (`DROP_WORDS`), so nothing changes on the device while you capture. Set `DROP_WORDS=` to
  forward everything.
* Stop the relay afterwards. Keep `credentials.json` private.
* These are **device** credentials, not your Petlibro account. They are not available from
  the Petlibro web API (none of its known endpoints returns them), so capturing the
  connection is the only practical way today.

### 2. Add the Polar to Mosquitto

In the Mosquitto broker app → *Configuration* → *Logins* add the captured username and password:

```yaml
logins:
  - username: <username from credentials.json>
    password: <password from credentials.json>
```

Recommended: restrict the Polar to its own topics with an ACL. Enable
`customize: {active: true, folder: mosquitto}` in the app and create
`/share/mosquitto/acl.conf` with `acl_file /share/mosquitto/accesscontrollist` and
`/share/mosquitto/accesscontrollist`:

```
# every existing user needs its rules once an ACL is active!
user homeassistant
topic readwrite #

user <polar username>
topic readwrite dl/PLAF109/<SERIAL>/#
topic read dl/PLAF109/device/broadcast/#
```

Restart the Mosquitto app and check that your other MQTT devices still connect.

### 3. Install the integration

HACS → *Integrations* → ⋮ → *Custom repositories* → `https://github.com/sweidinger/ha-polar-local`
(category *Integration*) → install **PETLIBRO Polar (local)** → restart Home Assistant.

*Settings → Devices & services → Add integration → PETLIBRO Polar (local)* and enter the
serial number.

### 4. Point the Polar to Home Assistant

Change the DNS record to `mqtt.us.petlibro.com → <Home Assistant IP>` and power-cycle the
Polar (or wait – it reconnects on its own). Within a minute the device in Home Assistant is
*Connected*, shows the temperature and the firmware version.

Optional, once everything works:

* Block internet access for the Polar in your firewall. It falls back to public DNS servers
  (8.8.4.4) when your DNS server does not answer, and would then reach the cloud again.
  Allow it temporarily for firmware updates.
* Remove the Polar from the Petlibro app / disable the cloud integration.

Going back to the cloud: delete the DNS record and power-cycle the Polar.

**Alternative without DNS override – Bluetooth:** once the Polar is known to the integration
and Home Assistant has an active Bluetooth proxy within reach, run
`polar_local.ble_provision` with your Wi-Fi name and password. The integration puts the Polar
into setup mode (`UNBIND`), sends Wi-Fi and broker (Home Assistant's IP, port 1883) over
Bluetooth and confirms the binding itself. The device then connects to Home Assistant's
broker directly. The MQTT login is not part of provisioning – the broker still needs the
captured credentials from steps 1–2. `UNBIND` resets the device settings to firmware defaults;
the action saves them first and writes them back (with cooling set point and plans) after
the restart, unless `restore_settings: false`.

## Entities

Everything firmware 3.0.18 can do is exposed (see [docs/API.md](docs/API.md)). Entities marked
*patched* need the patched firmware described in
[cooling-analysis.md](docs/cooling-analysis.md) and stay unavailable on stock firmware.

| Entity | Type | Notes |
|---|---|---|
| Lid | switch | on = open now for *Max. open duration* minutes, off = close |
| Plate position | select | rotates the plate (refused while a pet is detected) |
| Bell | button | plays the meal sound |
| Indicator LED | light | keeps a configured time window when switched |
| Cooling, Cooling set point | switch, number | *patched*; set point 2–20 °C, off 1 °C below |
| Lid open, Pet at bowl, Cooling running | binary sensors | `Cooling running` *patched* |
| Temperature, Next feeding | sensors | next plan with all plans as attributes |
| Sound, Show temperature faults on LED | switches (config) | the latter only decides whether probe/cooling faults turn the status LED red |
| Volume, Close delay, Ringer interval/duration, Lid IR check time / run time without IR check | numbers (config) | IR anti-pinch window while the lid closes (defaults 4 s / 2 s) |
| Anti-pinch lid/plate (mA) | numbers (config) | disabled by default – change only if you know why |
| Max. open duration | number (config) | used by the Lid switch, stored in Home Assistant |
| Ringer mode | select (config) | normal / smart (stops when the pet arrives) |
| LED schedule, Sound schedule + from/until | selects, times (config) | always / time window; times in local time, stored as UTC on the device |
| Restart, Reconnect Wi-Fi, Status refresh | buttons (diagnostic) | |
| Acknowledge anti-pinch / power loss / lid motor / plate motor / cooling fault | buttons (diagnostic) | `DEVICE_RESUME_SERVICE` |
| Factory reset | button (config) | disabled by default; erases settings and plans, keeps the binding |
| Cooling fault, Probe fault, Lid motor fault, Plate motor fault, Power loss over 8 h, Battery operation, IR sensor fault | problem binary sensors | from the device's event codes; cleared by the device or the matching button |
| Active faults, Last event, Last event code, Diagnostic log | diagnostic sensors | |
| Wi-Fi signal/network, Firmware, Last step, Plate homing, Power source, Battery, Update progress, Last seen, Connected, Cooling state | diagnostic | Battery, Auto threshold and Food grating (raw values) are disabled by default |

Not exposed on purpose: `UNBIND` as a button (stops cooling and resets the settings; used only
inside `ble_provision`), `DEVICE_CONFIG_SYNC` (does nothing),
`powerMode` and `irSensorIdenTimeout` (no effect in 3.0.18).

## Actions

| Action | What it does |
|---|---|
| `polar_local.set_plans` | Replaces all plans on the Polar. `plans`: list of `{plate, time, date?, duration?, need_thaw?, enable_audio?, audio_times?}`; local time; without `date` the next occurrence is used. Optional `opt_code` |
| `polar_local.clear_plans` | Removes all plans |
| `polar_local.feed_now` | Opens now (`plate`, `duration` optional) |
| `polar_local.stop_feeding` | Closes the lid |
| `polar_local.resume_fault` | Acknowledges a fault (`anti_pinch`, `power_off`, `door_motor`, `plate_motor`, `cooling`) |
| `polar_local.change_wifi` | Moves the Polar to another Wi-Fi (`ssid`, `password`) – a wrong password needs a new app setup |
| `polar_local.firmware_update` | `OTA_UPGRADE` with `url` and `version`; no signature check, no rollback |
| `polar_local.ble_provision` | Bluetooth setup: `ssid`, `password`, optional `host` (default: Home Assistant's IP), `port` (1883), `user_id` ("1"), `enter_setup` (send `UNBIND` first, default on), `match_mac`, `restore_settings` (default on), `timeout`. Returns address, MAC, RSSI, proxy and both status codes |
| `polar_local.send_command` | Raw JSON command for experiments (`topic`: service/config/ota/system/…) |

Example – plan the next three meals after refilling (one plate per meal, each plate
served once, so food never stays longer than 24 h):

```yaml
action: polar_local.set_plans
data:
  plans:
    - {plate: 1, time: "07:00", duration: 30}
    - {plate: 2, time: "12:30", duration: 30}
    - {plate: 3, time: "18:00", duration: 30}
```

The Polar rotates the plate to the front 30 minutes before each meal (cooling pause /
thaw), opens at the given time and keeps the lid open while the pet eats.

## Troubleshooting

* **Stuck after a reset / white blinking:** the Polar asks for binding on `system/post`; the
  integration answers it automatically (since 0.2.0). Cancel a half-finished app setup instead
  of resetting again.
* **Not connected:** check that `mqtt.us.petlibro.com` resolves to Home Assistant *for the
  Polar* and that the Mosquitto log shows `New client connected ... as <SERIAL>`.
  A `not authorised` means the login/ACL is wrong.
* **Plans run at the wrong time:** the time zone comes from Home Assistant's configuration;
  the device gets it on every reconnect.
* Enable debug logging:
  ```yaml
  logger:
    logs:
      custom_components.polar_local: debug
  ```

## Roadmap

* **Bluetooth discovery in the config flow** – set up a brand-new Polar directly from
  *Add integration*. Re-provisioning a known Polar already works with
  `polar_local.ble_provision` (protocol in [docs/API.md](docs/API.md#bluetooth-provisioning));
  a new device still needs its serial number and the captured credentials first.
* Cooling control: stock 3.0.14/3.0.18 ignore `coolSwitch` (it is stored but never read). A
  patched firmware makes cooling switchable and the set point adjustable; the integration
  supports it, the image itself is not distributed.
* Re-send the LED/sound time windows automatically after a DST change (they are stored in UTC).

## Credits

Protocol work based on captures of a real device. Ideas from
[rgnv/haos-petlibro-local](https://github.com/rgnv/haos-petlibro-local) (MIT).
