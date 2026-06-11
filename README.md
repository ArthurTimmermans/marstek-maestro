# Marstek Maestro

Local-first monitoring, control, and energy management for **Marstek Venus** batteries — over
Wi-Fi, no cloud, no Modbus.

> The "maestro" metaphor frames the goal: not just *reading* the battery, but *conducting* it
> alongside your solar forecast.

[![hassfest](https://github.com/ArthurTimmermans/marstek-maestro/actions/workflows/validate.yml/badge.svg)](https://github.com/ArthurTimmermans/marstek-maestro/actions/workflows/validate.yml)
[![HACS Action](https://github.com/ArthurTimmermans/marstek-maestro/actions/workflows/validate.yml/badge.svg)](https://github.com/ArthurTimmermans/marstek-maestro/actions/workflows/validate.yml)
[![Tests](https://github.com/ArthurTimmermans/marstek-maestro/actions/workflows/test.yml/badge.svg)](https://github.com/ArthurTimmermans/marstek-maestro/actions/workflows/test.yml)

---

## Why this exists

On the Venus E v3, the two existing Home Assistant paths each fall short:

- **jaapp/ha-marstek-local-api** works over Wi-Fi (UDP Open API) but exposes no cumulative
  charge/discharge **energy** sensors and no control layer.
- **ffunes/Marstek-Venus-Energy-Manager** offers full energy management but is **Modbus TCP only,
  over Ethernet**.

Marstek Maestro unifies both halves over Wi-Fi: a clean local integration **plus** an optional
forecast-driven energy manager, all over Wi-Fi UDP.

---

## Tier-1 support

- **Marstek Venus E v3** running firmware **v148 or newer**.
- Other Venus variants (C, D, A, v2) — best-effort; may work but are not officially supported.

## Requirements

- Home Assistant **2026.1.0** or newer.
- The Marstek device on the same LAN as Home Assistant.
- The Open API feature enabled in the **Marstek mobile app**.
- A **static IP** (or DHCP reservation) for the battery — the integration will not re-discover the
  device after an IP change.
- *(Optional, for the energy manager)*: a `sensor` entity exposing solar PV forecast (e.g.
  Forecast.Solar, Solcast).
- *(Optional)*: a `sensor` entity exposing grid power (e.g. HomeWizard P1) for telemetry
  pass-through and safety-envelope sanity checks.

---

## Install via HACS

1. In HACS, open the three-dots menu in the top right → **Custom repositories**.
2. Add `https://github.com/ArthurTimmermans/marstek-maestro` as an **Integration**.
3. Search HACS for "Marstek Maestro" and install.
4. Restart Home Assistant.
5. Go to **Settings → Devices & Services → Add Integration → Marstek Maestro**.
6. The integration will broadcast for devices; pick yours, or enter the IP manually.

---

## Configuration

All settings live in the integration's **Configure** flow (Options Flow). You can change them
after setup without re-adding the device.

| Setting                       | Default | Description                                                                 |
|-------------------------------|---------|-----------------------------------------------------------------------------|
| `read_only`                   | off     | **Never send any command to the battery** — only sensors load, controllers can't be enabled, no Auto-write on unload, `set_passive` is rejected. Use this if your firmware's UDP API wedges on writes (see below). |
| `poll_interval_s`             | 60      | Base poll cadence. Minimum 60 — going lower destabilises the device.        |
| `energy_unit_quirk`           | auto    | `auto` / `wh` / `kwh`. Auto-detects firmwares that report kWh-labelled-as-Wh. |
| `pv_forecast_entity`          | —       | Optional. Sensor exposing next-N-hours PV forecast in kWh.                  |
| `grid_power_entity`           | —       | Optional. Sensor exposing live grid power in W.                             |
| `manager_min_soc`             | 20      | %                                                                           |
| `manager_max_soc`             | 95      | %                                                                           |
| `manager_max_charge_w`        | 2500    | W                                                                           |
| `manager_max_discharge_w`     | 2500    | W                                                                           |
| `manager_stale_timeout_s`     | 300     | Manager fails safe to Auto if data is older than this.                      |

---

## Entities

### Power & energy

| Entity                                  | Unit | Notes                                                            |
|-----------------------------------------|------|------------------------------------------------------------------|
| `sensor.<device>_soc`                   | %    | Battery state of charge.                                          |
| `sensor.<device>_battery_power`         | W    | **Positive = charging**, negative = discharging.                  |
| `sensor.<device>_charge_power`          | W    | Always ≥0.                                                       |
| `sensor.<device>_discharge_power`       | W    | Always ≥0.                                                       |
| `sensor.<device>_charge_energy`         | kWh  | TOTAL_INCREASING — Energy-dashboard ready, no helpers needed.    |
| `sensor.<device>_discharge_energy`      | kWh  | TOTAL_INCREASING — Energy-dashboard ready, no helpers needed.    |
| `sensor.<device>_battery_temp`          | °C   |                                                                  |
| `sensor.<device>_battery_remaining`     | kWh  | Reported by the device.                                          |
| `sensor.<device>_battery_rated`         | kWh  | Reported by the device.                                          |
| `sensor.<device>_ongrid_power`          | W    |                                                                  |
| `sensor.<device>_offgrid_power`         | W    |                                                                  |
| `sensor.<device>_pv_power`              | W    |                                                                  |
| `sensor.<device>_total_pv_energy`       | kWh  | Firmware-reported.                                               |
| `sensor.<device>_total_grid_input_energy`  | kWh | Firmware-reported.                                            |
| `sensor.<device>_total_grid_output_energy` | kWh | Firmware-reported.                                            |
| `sensor.<device>_total_load_energy`     | kWh  | Firmware-reported.                                               |

### Mode & controls

- `select.<device>_operating_mode` — `Auto` / `AI` / `Manual` / `Passive` / `UPS`.
- `number.<device>_passive_power_w` — setpoint for Passive mode.
- `number.<device>_passive_duration_s` — countdown for Passive setpoint.
- `button.<device>_apply_passive_now` — one-shot apply of the current setpoint + duration.
- `switch.<device>_manager_enable` — gates the energy manager. **When off, the device returns to
  Auto.**
- `switch.<device>_exclude_car_from_battery` — gates the car-exclusion controller (see below).
- `switch.<device>_panel_led` — toggles the panel LED.
- `switch.<device>_ble_advertising` — toggles BLE advertising.

### Economics (savings & payback)

Inputs (set these to your real tariff and battery price):

- `number.<device>_grid_import_price` — what you pay per kWh imported (e.g. `0.28`).
- `number.<device>_grid_export_price` — what you're paid per kWh exported (e.g. `0.07`). Set `0`
  if you get nothing for feed-in.
- `number.<device>_battery_purchase_cost` — the one-time price you paid for the battery.

Outputs:

- `sensor.<device>_cost_savings` — cumulative money the battery has saved you.
- `sensor.<device>_battery_balance` — `purchase_cost − savings`. Starts at the price you paid,
  counts down to **0** at break-even, and goes **negative** once the battery is pure profit.
- `sensor.<device>_payback_time` — estimated **months** until break-even, based on your average
  daily savings so far. Shows *unknown* until there's at least a day of data, and `0` once paid off.

The currency is set once in the integration's **Configure** screen (default `EUR`).

### Diagnostics

`rssi`, `last_seen`, `firmware_version`, `ssid`, `ble_mac`, `wifi_mac`, `ip`, `manager_state`.

---

## Energy Dashboard setup

1. **Settings → Dashboards → Energy → Battery storage → Add battery system.**
2. **Energy going into the battery:** `sensor.<device>_charge_energy`.
3. **Energy coming out of the battery:** `sensor.<device>_discharge_energy`.

That's it. Both sensors are `total_increasing` and survive HA restarts.

> ⚠️ **If you also add the `battery_power` sensor for real-time monitoring, pick "Inverted".**
> Home Assistant's "Standard" battery-power option expects *positive = discharging*, but this
> integration uses *positive = charging* (see [protocol.md §3](docs/protocol.md)). With "Standard"
> the live **Power sources** graph shows charging as discharging (the battery reads as supplying
> power while it's actually filling). Choosing **Inverted** fixes it. Your daily charge/discharge
> **energy** bars are correct either way — they come from the split energy sensors above, not the
> power sign.

---

## How savings are calculated

Each poll, the integration adds to a running total using the energy that flowed since the last
poll and your **current** prices:

```
savings += (kWh discharged × import_price) − (kWh charged × export_price)
```

The reasoning, for a battery charged from your own surplus solar (self-consumption):

- every **kWh discharged** is a kWh you didn't have to **buy** from the grid → you save the
  *import* price;
- every **kWh charged** is solar you could have **sold** instead → you give up the *export* price.

The difference is the real value the battery added, and it naturally accounts for round-trip
losses (you discharge a little less than you charge). Because the total is built up incrementally,
**changing a price later only affects future savings** — it never rewrites history.

**Assumption / limitation:** this model assumes charging comes from surplus solar. If you charge
the battery *from the grid* (e.g. via the energy manager on a low-sun day), that charge is costed
at the export price rather than what you actually paid to import it, so savings can be slightly
optimistic in that case. Fine for normal self-consumption; worth knowing if you grid-charge heavily.

---

## Energy manager (forecast-driven)

The manager is **opt-in**: flip `switch.<device>_manager_enable` to **on**.

While enabled, the manager:
- Subscribes to your configured `pv_forecast_entity` (state-change driven).
- Re-evaluates every coordinator tick (default 60 s).
- Schedules **grid-charge windows via Passive mode** when forecast deficits warrant it.
- Otherwise leaves the device in **Auto** to let native self-consumption run.
- Fails safe to **Auto** when data is stale, when the forecast entity is unavailable, or when
  the safety envelope (SOC bounds, power caps) is breached.

> ⚠️ **Mutual exclusivity:** The manager uses Passive mode, which overrides the battery's native
> Auto self-consumption. When `manager_enable` is **off**, the integration sets `Auto` exactly
> once and stops writing — the battery is yours again.

---

## Keep the battery from charging your car

Use case: you run native self-consumption, but you don't want the battery draining into your EV
when it charges — the car should pull from the grid, the battery should keep covering the house.

Enable `switch.<device>_exclude_car_from_battery`. It's **opt-in** and leaves native mode alone
until the car actually charges.

**What it needs** (set in the integration's **Configure** screen):
- `car_power_entity` — your EV charger's power sensor (W).
- `grid_power_entity` — a whole-house net grid-power sensor (HomeWizard P1; `+` = importing).
- `car_charging_threshold_w` — how many watts counts as "charging" (default 100).

**How it behaves:**

| Situation | Battery |
|-----------|---------|
| Car not charging | Native **Auto** self-consumption — untouched |
| Car charging | **Passive** loop: drives net grid import → car power, so the grid pays for the car and the battery covers the house |
| Battery at min SOC | Paused (won't discharge below your floor) |
| Car stops charging | Returns to **Auto** |

It reuses the manager's safety settings (`manager_min_soc`, `manager_max_discharge_w`,
`manager_stale_timeout_s`). Watch `sensor.<device>_car_exclusion_state`
(`idle` / `controlling` / `failsafe` / `disabled`) to see what it's doing.

**Good to know:**
- Reaction lag is up to ~60 s when charging starts/stops (the poll interval), so the battery may
  briefly feed the car at the very start of a session.
- **Failsafe:** if Home Assistant stops responding mid-session, the Passive setpoint's countdown
  expires on the device and the battery reverts to Auto on its own.
- If the grid sensor drops out while charging, the battery is **paused** (rather than left to feed
  the car) until the reading returns.
- Don't run this and the forecast energy manager at the same time on the same battery — if both
  are enabled, car-exclusion takes priority while the car is charging.

---

## Services

### `marstek_maestro.set_passive`

Apply a Passive-mode setpoint with a countdown. Useful for scripts / automations.

```yaml
service: marstek_maestro.set_passive
data:
  config_entry_id: <pick the entry>
  power_w: 500      # +500 = discharge 500 W, -500 = charge 500 W (per device convention; see docs/protocol.md §3)
  duration_s: 60
```

---

## ⚠️ Some firmware wedges its Open API when you send commands

On at least one unit (`VenusE 3.0`), sending **control writes** over the UDP Open API (mode changes
via the energy manager, car-exclusion, the mode select, or `set_passive`) can wedge the device's
API: the battery stays online on Wi‑Fi (it still pings, still shows up in your router/UniFi) but
the Open API stops answering, so every entity goes **Unavailable** until you **power-cycle the
battery**. Plain *read* polling is unaffected — it runs fine for days.

If you hit this:

1. Power-cycle the battery to recover the API.
2. Turn on **Read-only** in the integration options. That loads only sensors and sends **zero**
   commands, ever — stable monitoring with no wedge risk.
3. If you want *control* (charging logic, car exclusion, zero-export), the reliable path on the
   Venus E v3 is **Modbus TCP over its wired Ethernet port** — see the Modbus projects linked in
   the design notes. Control over the Wi‑Fi UDP API is best treated as experimental.

## Troubleshooting

- **All entities suddenly "Unavailable" after a mode change / control action** — your firmware
  likely wedged its Open API (see the section above). Power-cycle the battery and enable
  **Read-only** mode.
- **"No devices found" during config flow** — your network may block UDP broadcasts. Click
  *Enter manually* and provide the IP from the Marstek app.
- **Polling silently returns empty data** — confirm the **Open API** feature is enabled in the
  Marstek mobile app and that the port matches (default `30000`).
- **Polling silently returns empty data** — confirm the **Open API** feature is enabled in the
  Marstek mobile app and that the port matches (default `30000`).
- **Energy values look 1000× off** — try the `energy_unit_quirk` override (`wh` or `kwh`). The
  derived `charge_energy` / `discharge_energy` sensors are immune to this bug; only the raw
  firmware counters are affected.
- **`battery_power` / `charge_power` / `discharge_power` stuck at 0** — some firmware (confirmed on
  `VenusE 3.0`) doesn't report `bat_power` in `ES.GetStatus`. The integration falls back to deriving
  battery power from the AC balance (`pv − ongrid − offgrid`). Check the **Download Diagnostics**
  output: `battery_power_source` will say `derived`. If charging shows up as discharging (or vice
  versa) on your unit, open an issue — it's a one-line sign flip.
- **Need the raw device data?** Settings → Devices & Services → Marstek Maestro → ⋮ →
  **Download diagnostics**. It includes the raw API payloads — the best thing to attach to an issue.
- **Need to debug a real device?** Run the CLI:

  ```bash
  python tools/marstek_probe.py discover
  python tools/marstek_probe.py call --host 192.168.x.y --method Bat.GetStatus
  python tools/marstek_probe.py call --host 192.168.x.y --method ES.GetMode --debug
  ```

---

## Development

```bash
git clone https://github.com/ArthurTimmermans/marstek-maestro
cd marstek-maestro
python -m venv .venv && source .venv/bin/activate
pip install -e .[test]
pytest
```

CI runs `hassfest`, `hacs/action`, and `pytest` on every push and PR.

---

## Project documents

- [`docs/project.md`](docs/project.md) — the brief.
- [`docs/questions.md`](docs/questions.md) — the decision register (Q001–Q030).
- [`docs/protocol.md`](docs/protocol.md) — Marstek Open API contract distilled from the PDF.
- [`docs/architecture.md`](docs/architecture.md) — component layout.
- [`docs/acceptance.md`](docs/acceptance.md) — concrete acceptance criteria.

The Marstek Open API specification PDF (Rev 2.0) ships under `docs/`.

---

## License

[MIT](LICENSE). Clean-room build from the Marstek Open API specification — no third-party
integration code was referenced. (See Q024 in the decision register.)
