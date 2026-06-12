# Marstek Venus E v3 — Modbus TCP

> Verified against a live `VenusE 3.0` (2026-06). Modbus TCP over the **wired
> Ethernet port** (firmware V144+). This is the robust transport — unlike the
> Wi-Fi UDP Open API, it tolerates control writes without wedging.

Default port **502**, unit/slave id **1**. All registers are read as **holding
registers (FC3)**. `value = raw × scale`.

## Monitoring registers

| Register | Field | Type | Scale | Unit | Notes |
|---------:|-------|------|------:|------|-------|
| 30001 | battery_power | i16 | 1 | W | **+ = charge, − = discharge** |
| 30100 | battery_voltage | u16 | 0.01 | V | |
| 30101 | battery_current | i16 | 0.1 | A | scale is ×0.1 (community map said 0.01 — wrong) |
| 30006 | ac_power | i16 | 1 | W | inverter / grid-tie AC power |
| 32200 | ac_voltage | u16 | 0.1 | V | |
| 32204 | ac_frequency | i16 | 0.1 | Hz | |
| 32105 | rated_capacity | u16 | 0.001 | kWh | 5120 → 5.12 kWh |
| 34002 | soc | u16 | 0.1 | % | |
| 34003 | cycle_count | u16 | 1 | | |
| 35000 | internal_temp | i16 | 0.1 | °C | |
| 33000 | total_charge | u32 | 0.01 | kWh | lifetime (2 regs) |
| 33002 | total_discharge | i32 | 0.01 | kWh | lifetime (2 regs) |
| 35100 | inverter_state | u16 | 1 | | enum (unconfirmed) |
| 30303 | wifi_rssi | i16 | −1 | dBm | stored positive |

Charge/discharge **energy** entities use 33000/33002 directly (the device's own
counters) — no integration needed, and they feed the savings/payback math.

## Control registers (writable)

To take control you must first **enable RS485 control mode** (write `21930` to
42000). The integration's control entities do this automatically.

| Register | Control | Values |
|---------:|---------|--------|
| 42000 | rs485_control_mode | enable `21930`, disable `21947` |
| 43000 | user_work_mode | `0` manual, `1` anti_feed (self-consumption), `2` trade |
| 42010 | force_mode | `0` standby, `1` charge, `2` discharge |
| 42020 | set_charge_power | 0–2500 W |
| 42021 | set_discharge_power | 0–2500 W |
| 44002 | max_charge_power | 0–2500 W |
| 44003 | max_discharge_power | 0–2500 W |
| 42011 | charge_to_soc | 10–100 % |
| 41200 | backup_function | on `0`, off `1` (inverted) |

### Typical control recipe

- **Native self-consumption:** `user_work_mode = anti_feed (1)`, `force_mode = standby (0)`.
- **Force-charge at N watts:** RS485 enable → `force_mode = charge (1)` → `set_charge_power = N`.
- **Force-discharge at N watts:** RS485 enable → `force_mode = discharge (2)` → `set_discharge_power = N`.
- **Cap discharge (e.g. don't dump into a car):** lower `max_discharge_power`, or
  use force_mode + a low discharge setpoint, while leaving work_mode in self-consumption.

On unload the integration returns the battery to `force_mode = standby` +
`work_mode = anti_feed` so it isn't left forcing.

## Sign conventions exposed to HA

`battery_power` keeps the integration's convention: **positive = charging**. For
the HA Energy Dashboard's battery-power option, select **Inverted** (same as the
UDP transport — see the main README).

## Source

Register addresses cross-checked against the community
[ViperRNMC/marstek_venus_modbus](https://github.com/ViperRNMC/marstek_venus_modbus)
`e_v3` map and verified field-by-field on hardware. Some firmware builds report
different addresses; if values look wrong, capture **Download Diagnostics** and
open an issue.
