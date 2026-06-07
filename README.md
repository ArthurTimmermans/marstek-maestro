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
- `switch.<device>_panel_led` — toggles the panel LED.
- `switch.<device>_ble_advertising` — toggles BLE advertising.

### Diagnostics

`rssi`, `last_seen`, `firmware_version`, `ssid`, `ble_mac`, `wifi_mac`, `ip`, `manager_state`.

---

## Energy Dashboard setup

1. **Settings → Dashboards → Energy → Battery storage → Add battery system.**
2. **Energy going into the battery:** `sensor.<device>_charge_energy`.
3. **Energy coming out of the battery:** `sensor.<device>_discharge_energy`.

That's it. Both sensors are `total_increasing` and survive HA restarts.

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

## Troubleshooting

- **"No devices found" during config flow** — your network may block UDP broadcasts. Click
  *Enter manually* and provide the IP from the Marstek app.
- **Polling silently returns empty data** — confirm the **Open API** feature is enabled in the
  Marstek mobile app and that the port matches (default `30000`).
- **Energy values look 1000× off** — try the `energy_unit_quirk` override (`wh` or `kwh`). The
  derived `charge_energy` / `discharge_energy` sensors are immune to this bug; only the raw
  firmware counters are affected.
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
