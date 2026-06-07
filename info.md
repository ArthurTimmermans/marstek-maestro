# Marstek Maestro

Local-first monitoring, control, and forecast-driven energy management for **Marstek Venus**
batteries — over Wi-Fi, no cloud, no Modbus.

## Tier-1

- Marstek Venus E v3, firmware v148+.

## What you get

- **Telemetry:** SOC, signed/split battery power, derived charge/discharge **energy** (kWh,
  Energy-Dashboard-ready with zero helpers), grid power, PV power, raw firmware counters,
  diagnostics.
- **Controls:** mode select (Auto / AI / Manual / Passive / UPS), passive setpoint (number +
  service), LED + BLE advertising switches, DOD number.
- **Opt-in energy manager:** forecast-driven scheduler that schedules grid-charge windows via
  Passive mode based on a Forecast.Solar / Solcast entity, with a configurable safety envelope
  (SOC bounds, power caps, stale-data failsafe).

## Requirements

- HA 2026.1.0+
- Open API enabled in the Marstek mobile app.
- Static IP / DHCP reservation for the battery.

See the [full README](https://github.com/ArthurTimmermans/marstek-maestro) for entity tables, setup,
troubleshooting and the energy-manager guide.
