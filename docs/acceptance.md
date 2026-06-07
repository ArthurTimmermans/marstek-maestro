# Acceptance Criteria — Marstek Maestro

> Companion to [project.md](project.md), [architecture.md](architecture.md), [protocol.md](protocol.md).
> Each criterion is **testable** — pytest, hassfest, HACS validation, or a manual smoke test on a real device.
> Status: **draft** · Last updated: 2026-06-07

---

## Legend

- **A** — automated test (pytest or GH Action) must pass.
- **M** — manual verification on a real Venus E v3 (logged in `docs/manual-smoke-log.md` per release).
- **C** — code-review checklist item.

---

## 1. Repository / distribution (Q022, Q023, Q025, Q026, Q030)

| ID    | Criterion                                                                                       | Type |
|-------|-------------------------------------------------------------------------------------------------|------|
| R-01  | `hacs.json` present and valid; HACS validation action passes on push to main.                   | A    |
| R-02  | `manifest.json` present with `domain: marstek_maestro`, `version`, `iot_class: local_polling`, `integration_type: hub`, `codeowners: ["@<arthur>"]`. | A    |
| R-03  | `hassfest` action passes on push to main.                                                       | A    |
| R-04  | `LICENSE` is MIT and includes the current year + author.                                        | C    |
| R-05  | `README.md` contains: install steps (HACS custom repo), entity table, service docs, config-flow walkthrough, troubleshooting, link to spec PDF. | C |
| R-06  | Repository is public on GitHub at first commit push.                                            | C    |
| R-07  | `info.md` renders sensibly in the HACS UI (HACS truncates long lines; keep it short).           | C    |
| R-08  | `pytest` action passes on push to main.                                                         | A    |
| R-09  | Tagging `vX.Y.Z` drafts a GitHub release with the changelog.                                    | M    |

---

## 2. UDP client (`api.py`, Q007, Q010)

| ID    | Criterion                                                                                                                                                | Type |
|-------|----------------------------------------------------------------------------------------------------------------------------------------------------------|------|
| U-01  | Test: `MarstekClient` binds its socket to `(0.0.0.0, port)` matching the device port. Inspecting `_socket.getsockname()` returns the device port.        | A    |
| U-02  | Test: two `client.call(...)` invocations issued concurrently complete sequentially — observed by the mock-UDP fixture's request log (no overlap).        | A    |
| U-03  | Test: when the mock drops the first response, the client retries and the call succeeds. Default 3 attempts, exponential back-off.                        | A    |
| U-04  | Test: when the mock drops all responses, the call raises `MarstekTimeout` after the configured retries.                                                  | A    |
| U-05  | Test: when the mock responds with `{"error": {"code": -32601, "message": "Method not found"}}`, the call raises `MarstekApiError(code=-32601)`.          | A    |
| U-06  | Test: an unsolicited datagram with an unknown `id` is dropped without affecting in-flight calls.                                                          | A    |
| U-07  | Test: `set_result: "ture"` (typo) parses to `True`. `set_result: false` parses to `False`.                                                                | A    |
| U-08  | Test: `client.discover()` finds the mock when run on the LAN broadcast address, within `timeout` seconds.                                                | A    |
| U-09  | Test: after `await client.aclose()`, the socket is released (`_socket._closed is True`).                                                                  | A    |
| U-10  | Manual: real Venus E v3 responds to all typed helper methods listed in [protocol.md § 2](protocol.md#2-method-catalogue) without raising.                 | M    |

---

## 3. Coordinator (`coordinator.py`, Q006, Q008, Q013)

| ID    | Criterion                                                                                                                                       | Type |
|-------|-------------------------------------------------------------------------------------------------------------------------------------------------|------|
| C-01  | Test: fast tier (`Bat`, `ES.GetStatus`, `ES.GetMode`) is called every tick; slow tier (`Wifi`, `BLE`) every 5th tick.                            | A    |
| C-02  | Test: Wh-quirk auto-detect triggers when `rated_capacity < 100` and applies ×1000 to all energy fields thereafter.                              | A    |
| C-03  | Test: `energy_unit_quirk: wh` forces no multiplier even if the rated capacity is small.                                                          | A    |
| C-04  | Test: `energy_unit_quirk: kwh` forces ×1000 always.                                                                                              | A    |
| C-05  | Test: `input_energy` / `output_energy` from `ES.GetMode` are multiplied by `0.1` before any other normalisation (protocol § 4.3).                | A    |
| C-06  | Test: Riemann integration: feeding a constant `+1000 W` for 1 hour (60 ticks at 60 s) yields `charge_energy_kwh += 1.0` ±0.01.                  | A    |
| C-07  | Test: Riemann integration with alternating sign: `+1000 W` for 30 min then `-1000 W` for 30 min yields `charge_energy += 0.5` AND `discharge_energy += 0.5`. | A    |
| C-08  | Test: a coordinator restart restores `charge_energy_kwh` / `discharge_energy_kwh` from `RestoreEntity` and continues integrating from there.    | A    |
| C-09  | Test: `dt` gap > 1 h is treated as a discontinuity and **not** integrated (avoids huge spurious counts after HA outages).                       | A    |
| C-10  | Test: `mode` parsed as string from spec-correct firmware AND as int from quirk firmware (defensive map).                                         | A    |
| C-11  | Test: `soc` returned as string is coerced to float.                                                                                              | A    |
| C-12  | Test: snapshot's `battery_power_w` sign matches protocol § 3 (positive = charge). `charge_power_w + discharge_power_w == abs(battery_power_w)`. | A    |
| C-13  | Manual: on a real device, energy counters increase only while the device reports non-zero `bat_power` of the matching sign.                     | M    |

---

## 4. Config flow (`config_flow.py`, Q005, Q009)

| ID    | Criterion                                                                                                                            | Type |
|-------|--------------------------------------------------------------------------------------------------------------------------------------|------|
| F-01  | Test: discovery step lists the mock device when broadcast finds it.                                                                  | A    |
| F-02  | Test: discovery step falls through to manual step when no devices found within timeout.                                              | A    |
| F-03  | Test: manual step accepts a host + port, validates with `Bat.GetStatus`, creates the entry.                                          | A    |
| F-04  | Test: manual step rejects a host where `Marstek.GetDevice` returns `ver: 147` (below floor) with an `errors["base"]` translation key.| A    |
| F-05  | Test: re-adding the same device (same `ble_mac`) aborts with `already_configured`.                                                   | A    |
| F-06  | Test: Options Flow lets the user change `pv_forecast_entity`, `grid_power_entity`, `energy_unit_quirk`, and manager bounds.          | A    |
| F-07  | Manual: config flow walks cleanly on a real network, discovers the real device, and the entry loads without errors in the HA log.   | M    |

---

## 5. Entities (Q012, Q013, Q014, Q015)

| ID    | Criterion                                                                                                                       | Type |
|-------|---------------------------------------------------------------------------------------------------------------------------------|------|
| E-01  | All entities listed in [architecture.md § 7](architecture.md#7-entity-model--quick-map) are created on entry load.              | A    |
| E-02  | `sensor.charge_energy` and `sensor.discharge_energy` have `state_class: total_increasing`, `device_class: energy`, `unit: kWh`. | A    |
| E-03  | Adding the integration's `charge_energy` / `discharge_energy` to the Energy Dashboard succeeds with no manual helpers.          | M    |
| E-04  | `select.operating_mode` round-trips: changing the option calls `ES.SetMode`, and the next coordinator tick reflects the new mode. | A  |
| E-05  | `number.passive_power_w` writes via `ES.SetMode(Passive, {power, cd_time})` using the current `passive_duration_s` value.       | A    |
| E-06  | `switch.manager_enable` off → on starts the manager loop; on → off calls `ES.SetMode(Auto)` and stops the loop.                | A    |
| E-07  | `switch.ble_advertising`: HA `is_on == True` corresponds to advertising enabled (spec inversion handled inside the switch).     | A    |
| E-08  | `button.apply_passive_now` triggers `ES.SetMode(Passive, ...)` once with the current setpoint + duration values.                 | A    |
| E-09  | All write operations log a single-line `INFO` with the method, params, and result.                                              | C    |
| E-10  | All entities share one HA `Device` keyed by `ble_mac`; users see one device, many entities.                                    | M    |
| E-11  | Diagnostic entities (`rssi`, `last_seen`, `firmware_version`, `manager_state`) have `entity_category: diagnostic`.              | A    |

---

## 6. Service: `marstek_maestro.set_passive` (Q014)

| ID    | Criterion                                                                                                                | Type |
|-------|--------------------------------------------------------------------------------------------------------------------------|------|
| S-01  | Test: calling the service with `power_w=500, duration_s=60` produces a single `ES.SetMode(Passive, {power:500, cd_time:60})`. | A |
| S-02  | Test: `power_w` outside `[-2500, 2500]` raises `ServiceValidationError`.                                                  | A    |
| S-03  | Test: `duration_s` outside `[1, 3600]` raises `ServiceValidationError`.                                                   | A    |
| S-04  | Test: omitting `config_entry_id` raises a clear error.                                                                    | A    |

---

## 7. Energy manager (`energy_manager.py`, Q016–Q019)

| ID    | Criterion                                                                                                                          | Type |
|-------|------------------------------------------------------------------------------------------------------------------------------------|------|
| M-01  | Test: with `manager_enable` off, no writes are issued regardless of forecast.                                                       | A    |
| M-02  | Test: flipping `manager_enable` off → on subscribes to the configured forecast entity. on → off unsubscribes AND sets device to Auto.| A   |
| M-03  | Test: stale coordinator data (last_seen > `stale_timeout_s`) → manager calls `ES.SetMode(Auto)`, sets `manager_state=failsafe`, logs WARN. | A |
| M-04  | Test: missing / unavailable forecast entity → same failsafe behaviour as M-03.                                                      | A    |
| M-05  | Test: a forecast predicting high PV tomorrow with current SOC > 50% → manager sets `Auto` (lets native handle).                     | A    |
| M-06  | Test: a forecast predicting zero PV tomorrow with current SOC < 30% → manager schedules a grid-charge window via `Passive` mode.    | A    |
| M-07  | Test: deadband prevents oscillation — if SOC delta vs target is within `deadband`, no new write happens.                            | A    |
| M-08  | Test: min-dwell prevents oscillation — same decision held for at least `min_dwell_s` before changing.                                | A    |
| M-09  | Test: while in an active Passive window, the manager re-applies the setpoint every `min(cd_time/2, 60)` s (protocol § 4.9).         | A    |
| M-10  | Test: a write that would push SOC past `max_soc` is refused; manager falls back to Auto and logs.                                   | A    |
| M-11  | Test: a write whose `|power|` exceeds the configured cap is clipped (not refused) to the cap.                                       | A    |
| M-12  | Manual: with a real Forecast.Solar entity and the real device, the manager produces a coherent 24 h schedule and stays stable.      | M    |

---

## 8. Unload / reload

| ID    | Criterion                                                                                                              | Type |
|-------|------------------------------------------------------------------------------------------------------------------------|------|
| L-01  | Test: `async_unload_entry` cancels the manager task, unsubscribes from forecast, closes the socket, removes platforms. | A    |
| L-02  | Test: `async_unload_entry` attempts `ES.SetMode(Auto)` once, swallowing exceptions if the device is unreachable.       | A    |
| L-03  | Manual: HA "Reload" of the entry succeeds without leaving zombie tasks or extra UDP sockets.                            | M    |

---

## 9. CLI diagnostic (`tools/marstek_probe.py`, Q029)

| ID    | Criterion                                                                                                       | Type |
|-------|-----------------------------------------------------------------------------------------------------------------|------|
| T-01  | `python tools/marstek_probe.py discover` prints found devices.                                                  | M    |
| T-02  | `python tools/marstek_probe.py call --host <ip> --method Bat.GetStatus` prints the raw JSON response.           | M    |
| T-03  | `--debug` flag dumps every send / receive datagram.                                                              | M    |
| T-04  | Script has zero HA imports — runnable from any Python 3.11+ env.                                                 | C    |

---

## 10. Definition of done for v1+v2

A release is **done** when:

1. All **A** criteria pass in CI on the release commit.
2. All **C** criteria are satisfied on review.
3. The release author runs every **M** criterion against their physical Venus E v3 and logs results
   in `docs/manual-smoke-log.md`.
4. The integration is installed from the HACS custom repo on a fresh HA OS install and:
   - Discovers the device, completes config flow.
   - Energy Dashboard shows charge / discharge entries on first day after install.
   - The manager (with a Forecast.Solar entity attached and `manager_enable` on) runs for 24 h
     without errors and without flapping the mode > 3 times per hour.
