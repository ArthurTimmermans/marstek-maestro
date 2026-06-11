# Marstek Open API — Protocol Contract

> Source of truth: `MarstekDeviceOpenApi.pdf` (Rev 2.0, 2026-01-06) shipped in this folder.
> This file is a clean-room distillation (per Q024). The PDF is the legal reference;
> any disagreement → re-read the PDF and update here.

---

## 1. Transport

- **JSON-RPC-shaped messages over UDP**, single datagram per request, single datagram per response.
- Device listens on a user-configured port (default `30000`, recommended range `49152–65535`).
- Device must be on the same LAN as the client (broadcast discovery uses LAN broadcast).
- The Open API feature must be enabled in the Marstek mobile app before any request will succeed.

### 1.1 Non-negotiables (Q007) — these are the reason it works at all over Wi-Fi

1. **Source port must equal destination port.** Bind the client UDP socket to the device's port
   (e.g. `(0.0.0.0, 30000)`) before sending. Otherwise the device silently drops the response.
2. **One in-flight request at a time per device.** Serialize calls through an `asyncio.Lock` (or
   single-consumer queue). Concurrent calls cause silent drops and occasional ID-mismatched replies.
3. **Retry with exponential back-off on timeout.** The device drops packets under load; default
   policy is 3 attempts at 2s / 4s / 8s before raising. Reset back-off on success.

### 1.2 Envelope

**Request**

| Field    | Type             | Notes                                                       |
|----------|------------------|-------------------------------------------------------------|
| `id`     | number or string | Client-assigned; correlate response. We use monotonic ints. |
| `method` | string           | e.g. `"Marstek.GetDevice"`, `"Bat.GetStatus"`.              |
| `params` | object           | Method-specific; always present even if just `{"id": 0}`.   |

**Successful response**

| Field    | Type             | Notes                                                  |
|----------|------------------|--------------------------------------------------------|
| `id`     | number or string | Echoes the request `id`.                               |
| `src`    | string           | Device identifier, e.g. `"VenusE-24215edb178f"`.       |
| `result` | object           | Method-specific payload; always contains `"id"`.       |

**Error response**

| Field   | Type   | Notes                                              |
|---------|--------|----------------------------------------------------|
| `id`    | number | Echoes the request `id`.                           |
| `src`   | string | Device identifier.                                 |
| `error` | object | `{ "code": int, "message": str, "data": any }`.    |

**Error codes** (per spec § 2.1)

| Code            | Name             | Meaning                                                |
|-----------------|------------------|--------------------------------------------------------|
| `-32700`        | Parse error      | Invalid JSON received by the device.                   |
| `-32600`        | Invalid Request  | Not a valid request object.                            |
| `-32601`        | Method not found | Method does not exist / not supported on this device.  |
| `-32602`        | Invalid params   | Bad parameters.                                        |
| `-32603`        | Internal error   | Internal device error.                                 |
| `-32000…-32099` | Server error     | Reserved for device-defined errors.                    |

### 1.3 Discovery

UDP **broadcast** to the device port (default `30000`) on the LAN subnet's broadcast address
(e.g. `192.168.1.255`):

```json
{"id": 0, "method": "Marstek.GetDevice", "params": {"ble_mac": "0"}}
```

Each device on the LAN replies (unicast) with its `Marstek.GetDevice` response (see § 2.1).
Collect replies for a window (~3–5s) then close.

---

## 2. Method catalogue

### 2.1 `Marstek.GetDevice` — discovery / basic info

**params**

| Field     | Type   | Notes                                              |
|-----------|--------|----------------------------------------------------|
| `ble_mac` | string | `"0"` for broadcast; specific BLE MAC for unicast. |

**result**

| Field       | Type              | Notes                                  |
|-------------|-------------------|----------------------------------------|
| `device`    | string            | `"VenusE"`, `"VenusC"`, `"VenusD"`, …  |
| `ver`       | number            | Firmware version (integer, e.g. 148).  |
| `ble_mac`   | string            | 12-hex BLE MAC, no separators.         |
| `wifi_mac`  | string            | 12-hex Wi-Fi MAC, no separators.       |
| `wifi_name` | string            | SSID the device is joined to.          |
| `ip`        | string            | Device LAN IP.                         |

### 2.2 `Wifi.GetStatus`

**params:** `{ "id": <int> }`

**result**

| Field      | Type             | Notes                            |
|------------|------------------|----------------------------------|
| `id`       | number           | Echoes request `id`.             |
| `wifi_mac` | string           | Wi-Fi MAC.                       |
| `ssid`     | string or null   | Joined SSID.                     |
| `rssi`     | number           | Signal strength, dBm.            |
| `sta_ip`   | string or null   | Device IP.                       |
| `sta_gate` | string or null   | Gateway.                         |
| `sta_mask` | string or null   | Subnet mask.                     |
| `sta_dns`  | string or null   | DNS server.                      |

### 2.3 `BLE.GetStatus`

**params:** `{ "id": <int> }`

**result**

| Field     | Type   | Notes                                    |
|-----------|--------|------------------------------------------|
| `id`      | number |                                          |
| `state`   | string | e.g. `"connect"` or `"disconnect"`.      |
| `ble_mac` | string | BLE MAC.                                 |

### 2.4 `Bat.GetStatus`

**params:** `{ "id": <int> }`

**result**

| Field            | Type            | Notes                                                 |
|------------------|-----------------|-------------------------------------------------------|
| `id`             | number          |                                                       |
| `soc`            | number          | State-of-charge, `%`. (Spec types this as `string`; firmwares observed return `number`.) |
| `charg_flag`     | boolean         | Charge permission flag.                               |
| `dischrg_flag`   | boolean         | Discharge permission flag.                            |
| `bat_temp`       | number or null  | Battery temperature, `°C`.                            |
| `bat_capacity`   | number or null  | Remaining capacity, `Wh` *(but see § 4 quirk)*.       |
| `rated_capacity` | number or null  | Rated capacity, `Wh` *(but see § 4 quirk)*.           |

### 2.5 `PV.GetStatus` — **Venus D/A only**, not Venus E

**params:** `{ "id": <int> }`

**result** (per-string; spec shows up to 4 strings)

| Field         | Type   | Notes                                |
|---------------|--------|--------------------------------------|
| `id`          | number |                                      |
| `pvN_power`   | number | String *N* DC power, `W`.            |
| `pvN_voltage` | number | String *N* DC voltage, `V`.          |
| `pvN_current` | number | String *N* DC current, `A`.          |
| `pvN_state`   | number | `1`: working, `0`: standby.          |

> Venus E reports PV power via `ES.GetStatus.pv_power` instead. Do not call this on Venus E.

### 2.6 `ES.GetStatus`

**params:** `{ "id": <int> }` (`id` may be `null` per spec)

**result**

| Field                      | Type            | Notes                                                       |
|----------------------------|-----------------|-------------------------------------------------------------|
| `id`                       | number or null  |                                                             |
| `bat_soc`                  | number or null  | Battery SOC, `%`.                                           |
| `bat_cap`                  | number or null  | Total battery capacity, `Wh` *(quirk § 4)*.                 |
| `pv_power`                 | number or null  | Solar charging power, `W`.                                  |
| `ongrid_power`             | number or null  | Grid-tied power, `W`. Sign convention: see § 3.             |
| `offgrid_power`            | number or null  | Off-grid (UPS) power, `W`.                                  |
| `bat_power`                | number or null  | Battery power, `W`. We treat **positive = charge** (Q015).  |
| `total_pv_energy`          | number or null  | Total solar energy, `Wh` *(quirk § 4)*.                     |
| `total_grid_output_energy` | number or null  | Total exported energy, `Wh` *(quirk § 4)*.                  |
| `total_grid_input_energy`  | number or null  | Total imported energy, `Wh` *(quirk § 4)*.                  |
| `total_load_energy`        | number or null  | Total load / off-grid energy consumed, `Wh` *(quirk § 4)*.  |

### 2.7 `ES.SetMode`

**params**

| Field    | Type   | Notes                                                                                                            |
|----------|--------|------------------------------------------------------------------------------------------------------------------|
| `id`     | number |                                                                                                                  |
| `config` | object | `{ "mode": <string>, "<mode>_cfg": <object> }`. `mode` ∈ `"Auto"`, `"AI"`, `"Manual"`, `"Passive"`, `"UPS"`.     |

**config object — per mode**

`auto_cfg`: `{ "enable": 1 }`
`ai_cfg`: `{ "enable": 1 }`
`manual_cfg`:
- `time_num`: number, time slot index, Venus C/E supports `0–9`.
- `start_time`: `"hh:mm"`
- `end_time`: `"hh:mm"`
- `week_set`: number, 7-bit bitmap (bit 0 = Monday, bit 6 = Sunday); MSB is invalid. `127` = every day.
- `power`: number, `W`. **Sign:** positive = discharge, negative = charge *(verify on device — spec is silent; jaapp's behaviour suggests this convention; pin during hardening).*
- `enable`: `1` to enable the slot, `0` to disable.

`passive_cfg`:
- `power`: number, `W`. Sign as `manual_cfg.power`.
- `cd_time`: number, `s`. Countdown after which the setpoint expires and the device returns to its previous mode (per observation; spec doesn't specify). Treat as required.

`ups_cfg`: `{ "enable": 1 }`

**result**

| Field        | Type    | Notes                                                                |
|--------------|---------|----------------------------------------------------------------------|
| `id`         | number  |                                                                      |
| `set_result` | boolean | `true` on success; `false` on failure. (Spec misspells as `"ture"`.) |

### 2.8 `ES.GetMode`

**params:** `{ "id": <int> }`

**result**

| Field           | Type           | Notes                                                                     |
|-----------------|----------------|---------------------------------------------------------------------------|
| `id`            | number or null |                                                                           |
| `mode`          | string or null | Spec types as `number` then uses string values — treat as string.         |
| `ongrid_power`  | number or null | Grid-tied power, `W`.                                                     |
| `offgrid_power` | number or null | Off-grid power, `W`.                                                      |
| `bat_soc`       | number or null | SOC, `%`.                                                                 |
| `ct_state`      | number or null | CT status: `0` not connected, `1` connected. Valid in Auto / AI mode.     |
| `a_power`       | number or null | Phase A power, `W` (Auto/AI only).                                        |
| `b_power`       | number or null | Phase B power, `W` (Auto/AI only).                                        |
| `c_power`       | number or null | Phase C power, `W` (Auto/AI only).                                        |
| `total_power`   | number or null | CT total power, `W` (Auto/AI only).                                       |
| `input_energy`  | number or null | Cumulative input energy, `Wh` × 0.1 (i.e. multiply raw value by 0.1).     |
| `output_energy` | number or null | Cumulative output energy, `Wh` × 0.1.                                     |

### 2.9 `EM.GetStatus`

**params:** `{ "id": <int> }`

**result** — same fields as the CT-related fields of `ES.GetMode` (Auto/AI mode only):

| Field           | Type           | Notes                                  |
|-----------------|----------------|----------------------------------------|
| `id`            | number or null |                                        |
| `ct_state`      | number or null |                                        |
| `a_power`       | number or null | `W`                                    |
| `b_power`       | number or null | `W`                                    |
| `c_power`       | number or null | `W`                                    |
| `total_power`   | number or null | `W`                                    |
| `input_energy`  | number or null | `Wh × 0.1`                             |
| `output_energy` | number or null | `Wh × 0.1`                             |

### 2.10 `DOD.SET` — depth-of-discharge

**params**

| Field   | Type   | Notes                                |
|---------|--------|--------------------------------------|
| `id`    | number |                                      |
| `value` | number | DOD value, **range 30–88**. Default 88. |

**result**: `{ "id": <int>, "set_result": <bool> }`

> Spec § 3.8 names the field `Value` (capital V) in the param table but lowercase in the example.
> Use **lowercase** `value` — examples are authoritative for actually-working firmware.

### 2.11 `Ble.Adv` — toggle BLE advertising

**params**

| Field    | Type   | Notes                                  |
|----------|--------|----------------------------------------|
| `id`     | number |                                        |
| `enable` | number | `0`: enable advertising, `1`: disable. |

> Counter-intuitive: `0 = enable`. Spec is explicit. Wrap with a friendly switch in HA so users don't have to remember.

**result**: `{ "id": <int>, "set_result": <bool> }`

### 2.12 `Led.Ctrl` — panel LED

**params**

| Field   | Type   | Notes                |
|---------|--------|----------------------|
| `id`    | number |                      |
| `state` | number | `1`: on, `0`: off.   |

**result**: `{ "id": <int>, "set_result": <bool> }`

---

## 3. Sign conventions (normalised — what we expose to HA)

The spec is inconsistent and silent on signs in several places. We pick one convention and enforce
it in `coordinator.py` before exposing values to entities. **These are the post-normalisation
contract.** (Q015.)

| Sensor                | Sign                                                          |
|-----------------------|---------------------------------------------------------------|
| `battery_power`       | `>0` charging the battery, `<0` discharging.                  |
| `charge_power`        | Always `≥0` — `max(battery_power, 0)`.                        |
| `discharge_power`     | Always `≥0` — `max(-battery_power, 0)`.                       |
| `ongrid_power`        | `>0` exporting to grid, `<0` importing. *(Confirmed on VenusE 3.0: +198 W while discharging.)* |
| `pv_power`            | Always `≥0`.                                                  |
| `charge_energy_kwh`   | Monotonic, `≥0`. Riemann integral of `charge_power`.          |
| `discharge_energy_kwh`| Monotonic, `≥0`. Riemann integral of `discharge_power`.       |

If hardware testing shows the device's raw sign differs, **flip it in `coordinator.py` only** — never in entities.

---

## 4. Firmware quirks

### 4.1 Wh-vs-kWh 1000× bug (Q006)

Some firmware versions report energy fields (`bat_cap`, `rated_capacity`, `bat_capacity`,
`total_pv_energy`, `total_grid_*_energy`, `total_load_energy`) **in kWh while labelled as Wh** —
i.e. values are 1000× smaller than the spec promises. Symptom: a Venus E v3 reporting
`rated_capacity: 5` (kWh-as-Wh) instead of `5120` (correct Wh).

**Detection**: on first successful `Bat.GetStatus`, compare `rated_capacity` to the expected
range for the device family (Venus E v3 ≈ `5120 Wh`). If it's < `100`, set `energy_unit_quirk =
True` and apply `×1000` to all energy/capacity fields from then on.

**Override**: a config option `energy_unit_quirk: auto | wh | kwh` lets the user force the
multiplier. Default `auto`.

**Centralisation**: apply the correction once in `coordinator.py._normalise()`. Entities consume
already-corrected values.

### 4.2 `ES.GetStatus` flakiness on some v3 firmware (Q005)

On some pre-v148 v3 firmware, `ES.GetStatus` returns `-32601 Method not found` or hangs.
Mitigation: gate on `ver ≥ 148` from `Marstek.GetDevice` during config flow; refuse setup if
older. (Hard-require per Q005.)

### 4.3 `input_energy` / `output_energy` scaling on `ES.GetMode` / `EM.GetStatus`

Spec § 3.6.3 and § 3.7.1 footnote these as `[Wh] (×0.1)` — i.e. **multiply the raw integer value
by 0.1 to get Wh**. Apply this in `coordinator.py._normalise()` before any further unit
conversion. Then apply the Wh-vs-kWh quirk (§ 4.1) if active. Then convert Wh → kWh for entity
exposure.

### 4.4 `mode` field type inconsistency

Spec § 3.6.3 types `mode` as `number` but the example value is a string (`"Auto"`). All observed
firmware returns a string. Parse as string; if a number sneaks through, map `{0: "Auto", 1: "AI",
2: "Manual", 3: "Passive", 4: "UPS"}` defensively. *(Pin actual numeric mapping when seen.)*

### 4.5 `soc` type inconsistency on `Bat.GetStatus`

Spec § 3.4.1 types `soc` as `string` but example returns it as `number`. Coerce to `int` /
`float` defensively.

### 4.6 `Ble.Adv` enable-flag inversion

Spec § 3.9: `0: enable, 1: disable` — opposite of every other switch. Document loudly in code;
flip in `switch.py` so the HA switch's `is_on` matches user intuition (`is_on == True` means
advertising enabled).

### 4.7 `set_result` typo

Spec example responses spell `true` as `"ture"` in several places (§ 3.6.2, § 3.8, § 3.9, § 3.10).
This is a spec typo, not device behaviour — actual devices return a real JSON boolean. Treat any
truthy non-`false` value as success when parsing.

### 4.8 No `total_load_energy` on Venus C (per spec § 4.1)

Venus C lacks PV-related fields. We don't expose PV entities when `device != "VenusE"` etc.
Driven by the device family detected in config flow.

### 4.9 `passive_cfg.cd_time` behaviour

After `cd_time` seconds, the device exits Passive mode and returns to whatever mode was previously
active. For continuous control, the manager must re-apply Passive before the countdown expires
(we re-apply every `min(cd_time/2, 60)` seconds while a Passive setpoint is active).

### 4.10 `ES.GetStatus` omits `bat_power` on Venus E 3.0 (CONFIRMED on hardware)

Confirmed against a real `VenusE 3.0` (fw on port 2256, 2026-06): `ES.GetStatus` returns **no
`bat_power` field at all**, despite the spec listing it. Observed payload while discharging:

```json
{ "bat_soc": 69, "bat_cap": 5120, "pv_power": 0,
  "ongrid_power": 198, "offgrid_power": 0,
  "total_grid_input_energy": 7069, "total_grid_output_energy": 4318,
  "total_load_energy": 0, "total_pv_energy": 0 }
```

**Symptom:** `battery_power`, `charge_power`, `discharge_power` all stuck at 0 (the code read a
missing field as `None`).

**Fix (in `coordinator._normalise`):** when `bat_power` is absent, derive it from the AC power
balance —

```
battery_power_w (charge +) = pv_power - ongrid_power - offgrid_power
```

Sign basis (from the observed discharge sample + the energy totals): `ongrid_power > 0` means
**exporting** (battery discharging), so a discharging battery yields a negative `battery_power_w`,
matching the `+ = charge` convention (§3). `total_grid_output_energy` accumulates during discharge,
which corroborates positive-ongrid = export.

We prefer the device's `bat_power` when it *is* present (spec-compliant firmware), and only derive
when it's missing. The snapshot records which path was used in `battery_power_source`
(`device` / `derived` / `unknown`), visible in **Download Diagnostics**.

> ⚠️ The charging-direction sign is inferred from one discharge sample plus the energy-total
> reasoning, not yet confirmed with a live charging sample. If charging ever shows up as discharge
> (or vice-versa), flip the sign of the derivation in `coordinator.py` only.

### 4.12 Open API wedges on control writes (CONFIRMED on hardware)

Confirmed on a `VenusE 3.0` (2026-06): issuing **control writes** (`ES.SetMode`, e.g. a Passive
setpoint from the car-exclusion controller) wedged the device's Open API. After the write, the
battery stayed associated to Wi‑Fi — it still answered ICMP ping and appeared online in UniFi — but
the UDP Open API (port 2256) **stopped responding entirely**, even from the same subnet. Every HA
entity went unavailable. Only a **power-cycle of the battery** restored the API. Plain *read*
polling (`Bat`/`ES.GetStatus`/`ES.GetMode`/`Wifi`/`BLE`) ran cleanly for a full day before any
write was attempted.

**Implication:** on this firmware, the Open API is reliable for **monitoring** but not for
**control**. The integration provides a **read-only mode** (`CONF_READ_ONLY`) that loads only the
sensor platform, prevents the controllers from being enabled, skips the unload "return to Auto"
write, and rejects `set_passive` — i.e. it sends zero commands. For reliable control on the
Venus E v3, use **Modbus TCP over the wired Ethernet port** instead (separate, robust stack).

> Whether this affects all firmware or just some builds is unknown; control writes are therefore
> treated as best-effort/experimental over the UDP API, and read-only is the safe default for
> affected units.

### 4.11 Custom API port

The Open-API UDP port is user-set in the Marstek app (default 30000, recommended 49152–65535).
One confirmed unit uses **2256**. The integration takes the port in config flow; the CLI probe
takes `--port`. Discovery (`Marstek.GetDevice` broadcast) does not cross subnets/VLANs.

---

## 5. Component support matrix (per spec § IV)

| Component / Method       | Venus C/E | Venus D/A |
|--------------------------|-----------|-----------|
| `Marstek.GetDevice`      | ✓         | ✓         |
| `Wifi.GetStatus`         | ✓         | ✓         |
| `BLE.GetStatus`          | ✓         | ✓         |
| `Bat.GetStatus`          | ✓         | ✓         |
| `PV.GetStatus`           | ✗         | ✓         |
| `ES.GetStatus`           | ✓         | ✓         |
| `ES.SetMode`             | ✓         | ✓         |
| `ES.GetMode`             | ✓         | ✓         |
| `EM.GetStatus`           | ✓         | ✓         |
| `DOD.SET`                | ✓         | ✓         |
| `Ble.Adv` *(Ble_block)*  | ✓         | ✓ *(Ble_Ctrl)* |
| `Led.Ctrl`               | ✓         | ✓         |

For Venus E (our tier-1 target), `PV.GetStatus` is **not** called. PV data comes from
`ES.GetStatus.pv_power`.

---

## 6. Implementation contract (what `api.py` must guarantee)

1. Bind one shared UDP socket per device on `(0.0.0.0, <device_port>)`.
2. Serialize all outbound requests on that socket via `asyncio.Lock`. No exceptions.
3. Send → wait → on timeout, retry with exponential back-off (default `3 attempts, 2s base`).
4. Correlate responses by `id`. Drop any unsolicited / mismatched response with a debug log.
5. Parse `error` objects and raise a typed `MarstekApiError(code, message, data)`.
6. Normalise the `set_result` typo (`"ture"` → `True`).
7. Expose `client.call(method, params)` returning the parsed `result` dict, plus typed helpers
   (`client.bat_get_status()`, `client.es_get_status()`, `client.es_set_mode(...)`, …).
8. Provide an async `client.discover(timeout=5.0)` classmethod that does the broadcast and yields
   discovered devices.
9. Provide an `await client.aclose()` that releases the socket cleanly.

---

## 7. Change log

- **2026-06-07** — first draft, distilled from `MarstekDeviceOpenApi.pdf` Rev 2.0 (2026-01-06).
  Quirks list seeded from public knowledge (jaapp's README, ffunes' behavioural notes — code never
  read, per Q024 clean-room policy).
