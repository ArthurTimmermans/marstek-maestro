# Architecture — Marstek Maestro

> Companion to [project.md](project.md), [questions.md](questions.md), [protocol.md](protocol.md).
> Status: **draft** · Last updated: 2026-06-07

---

## 1. Component layout

```
custom_components/marstek_maestro/
├── __init__.py            # async_setup_entry / async_unload_entry / service registration
├── manifest.json          # domain, name, version, iot_class=local_polling, dependencies, min HA
├── const.py               # DOMAIN, PLATFORMS, POLL_BASE_S, POLL_SLOW_RATIO, defaults, keys
├── api.py                 # MarstekClient — async UDP DatagramProtocol, same-port, serialized
├── coordinator.py         # MarstekCoordinator(DataUpdateCoordinator) — tiered polling + normalisation + energy
├── config_flow.py         # UDP broadcast discovery + manual IP fallback + entity-id selectors
├── energy_manager.py      # Forecast-driven scheduler (v2) — opt-in via manager_enable switch
├── entity.py              # Shared MarstekEntity base — DeviceInfo, availability, coordinator wiring
├── sensor.py              # Telemetry entities (Q012)
├── select.py              # operating_mode (Auto/AI/Manual/Passive/UPS)
├── switch.py              # manager_enable, led, ble_adv
├── number.py              # passive_power_w, passive_duration_s, dod, min_soc, max_soc, max_charge_w, max_discharge_w
├── button.py              # apply_passive_now (one-shot)
├── services.yaml          # set_passive service descriptor
├── strings.json           # config-flow + entity translation source
└── translations/
    └── en.json
```

### Top-level repo

```
marstek-maestro/
├── custom_components/marstek_maestro/   # (above)
├── docs/                                # project.md, questions.md, protocol.md, this file, acceptance.md, PDF
├── tests/                               # pytest suite + mock-UDP battery fixture
├── tools/marstek_probe.py               # standalone CLI diagnostic
├── .github/workflows/{validate.yml,test.yml,release.yml}
├── hacs.json
├── LICENSE                              # MIT (Q023)
├── README.md
├── info.md                              # HACS landing page (rendered in HACS UI)
└── .gitignore
```

---

## 2. Data flow

```
                   ┌──────────────────────────────────────────────────┐
                   │              custom_components/marstek_maestro    │
                   │                                                  │
   UDP datagrams   │   ┌─────────┐    ┌────────────┐   ┌──────────┐  │
   (Wi-Fi, port    │   │ api.py  │───►│coordinator │──►│ entities │  │
    binding =      │◄──┤Datagram │◄───┤   .py      │   │ (sensor/ │  │
    device_port)   │   │Protocol │    │tiered poll │   │  select/ │  │
                   │   └─────────┘    │+ normalise │   │  switch/ │  │
   Marstek Venus   │       ▲          │+ integrate │   │  number/ │  │
                   │       │          │  energy    │   │  button) │  │
                   │       │          └─────┬──────┘   └──────────┘  │
                   │       │                │ snapshot               │
                   │       │ writes         ▼                        │
                   │       │          ┌────────────────┐             │
                   │       └──────────┤ energy_manager │             │
                   │                  │      .py       │             │
                   │                  │ (forecast →    │             │
                   │                  │  schedule →    │             │
                   │                  │  Passive set)  │             │
                   │                  └────────────────┘             │
                   │                          ▲                      │
                   └──────────────────────────┼──────────────────────┘
                                              │ reads entity_id
                                  external HA forecast sensor
                                  (Forecast.Solar / Solcast / …)
```

---

## 3. `api.py` — UDP client design

### Class shape (sketch)

```python
class MarstekClient:
    @classmethod
    async def discover(cls, *, port: int = 30000, broadcast: str = "255.255.255.255",
                       timeout: float = 5.0) -> list[DiscoveredDevice]: ...

    def __init__(self, host: str, port: int = 30000, *,
                 timeout: float = 2.0, retries: int = 3,
                 backoff_base: float = 2.0): ...

    async def connect(self) -> None: ...        # bind socket + start DatagramProtocol
    async def aclose(self) -> None: ...

    async def call(self, method: str, params: dict | None = None) -> dict:
        """Send a JSON-RPC request, return parsed `result` dict. Raises MarstekApiError /
        MarstekTimeout. Serialized on internal lock."""

    # Typed helpers (one per documented method) — wrap `call()` and shape params.
    async def get_device(self) -> DeviceInfo: ...
    async def wifi_get_status(self) -> WifiStatus: ...
    async def ble_get_status(self) -> BleStatus: ...
    async def bat_get_status(self) -> BatStatus: ...
    async def es_get_status(self) -> EsStatus: ...
    async def es_get_mode(self) -> EsMode: ...
    async def es_set_mode(self, mode: Mode, cfg: dict) -> bool: ...
    async def em_get_status(self) -> EmStatus: ...
    async def dod_set(self, value: int) -> bool: ...
    async def ble_adv(self, *, enabled: bool) -> bool: ...    # flips Ble.Adv inversion
    async def led_ctrl(self, *, on: bool) -> bool: ...
```

### Internals

- `_socket`: one `socket.socket(SOCK_DGRAM)` per client, bound to `("0.0.0.0", port)` — **same port
  as the device** (Q007). The OS will route the device's reply back to this socket.
- `_protocol`: `asyncio.DatagramProtocol` subclass; `datagram_received()` deserialises JSON,
  resolves the matching `Future` in `_pending: dict[int, Future]` by `id`.
- `_lock`: `asyncio.Lock()`; `call()` acquires the lock before sending — strict single in-flight.
- `_id`: monotonic counter starting at `1` (the spec example uses `0` for discovery; we use `≥1`
  for non-discovery calls to make collisions easier to spot).
- Retry: on `asyncio.TimeoutError`, retry `retries` times with exponential back-off
  (`backoff_base * 2 ** attempt`). All retries happen inside the same `_lock` acquisition — no
  new request preempts.
- Discovery: `discover()` doesn't use `_lock`; it opens a temporary socket bound to the broadcast
  port, sends the broadcast, and collects unicast replies for `timeout` seconds.

### Errors

```python
class MarstekError(HomeAssistantError): ...
class MarstekTimeout(MarstekError): ...
class MarstekApiError(MarstekError):
    code: int; message: str; data: object
```

---

## 4. `coordinator.py` — tiered polling + normalisation + energy integration

### Polling tiers (Q008)

- **Fast (every 60s)**: `Bat.GetStatus`, `ES.GetStatus`, `ES.GetMode`. These drive all live
  power / SOC / mode entities.
- **Slow (every 5× = 300s)**: `Wifi.GetStatus`, `BLE.GetStatus`. Diagnostics.
- **Once at setup + on demand**: `Marstek.GetDevice`. Firmware version, MACs, device family.

A single `_async_update_data()` runs at the fast cadence. It tracks a tick counter and includes
the slow methods every 5th tick.

### Normalisation (Q006, § 4 of protocol.md)

The coordinator's `_normalise()` turns raw protocol responses into a single canonical
`MarstekSnapshot` dataclass:

```python
@dataclass
class MarstekSnapshot:
    # device
    device: str            # "VenusE"
    firmware: int          # 148
    ip: str
    wifi_mac: str
    ble_mac: str

    # battery
    soc_pct: float                # 0–100
    bat_temp_c: float | None
    bat_remaining_kwh: float | None
    bat_rated_kwh: float | None
    charg_flag: bool
    dischrg_flag: bool

    # power (signed: + = charge for battery; + = export for grid)
    battery_power_w: float | None
    charge_power_w: float          # max(battery_power_w, 0)
    discharge_power_w: float       # max(-battery_power_w, 0)
    ongrid_power_w: float | None
    offgrid_power_w: float | None
    pv_power_w: float | None

    # cumulative energy (kWh)
    charge_energy_kwh: float       # derived (Riemann) — TOTAL_INCREASING
    discharge_energy_kwh: float    # derived (Riemann) — TOTAL_INCREASING
    total_pv_energy_kwh: float | None       # raw from ES.GetStatus, normalised
    total_grid_input_energy_kwh: float | None
    total_grid_output_energy_kwh: float | None
    total_load_energy_kwh: float | None

    # mode / CT
    mode: Mode             # Auto | AI | Manual | Passive | UPS
    ct_state: int | None
    a_power_w: float | None
    b_power_w: float | None
    c_power_w: float | None

    # diagnostics
    rssi: int | None
    ssid: str | None
    ble_state: str | None
    last_seen: datetime
```

Normalisation steps, in order:

1. Apply `×0.1` to `input_energy` / `output_energy` from `ES.GetMode` / `EM.GetStatus` (protocol § 4.3).
2. Apply Wh-vs-kWh quirk multiplier if `energy_unit_quirk` is on (§ 4.1).
3. Convert all energy fields Wh → kWh by dividing by 1000.
4. Coerce `soc` to float (§ 4.5).
5. Coerce `mode` to enum (§ 4.4).
6. Coerce `set_result` "ture" → `True` (§ 4.7).
7. Apply sign normalisation per protocol § 3.

### Wh-quirk auto-detection

On the first successful `Bat.GetStatus`:

```python
raw_rated = result["rated_capacity"]
if energy_unit_quirk_setting == "auto":
    quirk_active = raw_rated is not None and raw_rated < 100
elif energy_unit_quirk_setting == "wh":
    quirk_active = False
elif energy_unit_quirk_setting == "kwh":
    quirk_active = True
```

Logged once at INFO level; persisted in coordinator state for the lifetime of the entry.

### Energy integration (Q013)

The coordinator owns two monotonic accumulators: `charge_energy_kwh` and `discharge_energy_kwh`.
Each tick:

```python
now = utcnow()
dt_h = (now - self._last_tick).total_seconds() / 3600
if 0 < dt_h < 3600:  # sanity bound — skip first tick and absurd gaps
    self._charge_kwh += max(battery_power_w, 0) * dt_h / 1000
    self._discharge_kwh += max(-battery_power_w, 0) * dt_h / 1000
self._last_tick = now
```

`RestoreEntity` on the corresponding sensor entities re-seeds these on startup. (Initialisation
detail: the coordinator exposes them; the *entity* persists them via `async_get_last_state` and
feeds the value back into the coordinator on its `async_added_to_hass`.)

This gives `state_class: total_increasing`, `device_class: energy`, `unit_of_measurement: kWh` —
all the Energy Dashboard needs, with **zero user helpers**, and immune to the Wh-vs-kWh firmware
bug (derived from power, not from the buggy raw counters).

---

## 5. `config_flow.py`

### Step 1 — `async_step_user`

- Run `MarstekClient.discover(timeout=5)` on the LAN broadcast address.
- If ≥1 device found: present a select with `device + ip + ble_mac` per entry, plus
  `"Enter manually"` option.
- If 0 devices found: jump directly to step 2.

### Step 2 — `async_step_manual`

- Inputs: `host` (IP, required), `port` (default 30000), `name` (optional).
- Validate by instantiating a client, calling `Marstek.GetDevice` + `Bat.GetStatus`.
- Reject if `ver < 148` (Q005 hard requirement) with a clear error string.
- Set `unique_id = ble_mac` to prevent duplicate entries; `_abort_if_unique_id_configured()`.

### Step 3 — `async_step_options` (also reachable via Options Flow)

- `energy_unit_quirk`: `auto` (default) / `wh` / `kwh`.
- `pv_forecast_entity` (optional, entity selector restricted to `sensor`).
- `grid_power_entity` (optional, entity selector restricted to `sensor.power`).
- `manager_min_soc` (default 20).
- `manager_max_soc` (default 95).
- `manager_max_charge_w` (default 2500).
- `manager_max_discharge_w` (default 2500).
- `manager_stale_timeout_s` (default 300).
- `poll_interval_s` (default 60, min 60).

### Options Flow

Same fields as step 3, editable post-setup. Reload the integration on save.

---

## 6. `energy_manager.py` — v2 forecast-driven scheduler

### Trigger model

The manager is **opt-in** via the `manager_enable` switch (Q017). When the switch is on:

- The manager subscribes to the configured `pv_forecast_entity` (state-change listener) and
  re-evaluates whenever the forecast updates.
- It also re-evaluates every coordinator tick (60s), using cached forecast data.

When the switch is off:

- On the transition `on → off`, the manager unsubscribes and immediately calls
  `es_set_mode(Auto)` to hand control back to native self-consumption.
- The manager never writes to the device while disabled. Other write controls (manual mode
  select, set_passive service) remain available.

### Decision loop (single evaluation)

```
inputs: snapshot, forecast_next_24h_kwh_per_hour, opts (min/max SOC, caps, stale timeout)

1. Pre-checks:
   - if snapshot.last_seen older than stale_timeout → call ES.SetMode(Auto), log warn, exit.
   - if forecast entity unavailable or stale → call ES.SetMode(Auto), log warn, exit.

2. Compute energy budget:
   - predicted_pv_kwh_today_remaining
   - predicted_pv_kwh_tomorrow
   - current_bat_kwh = soc_pct/100 * bat_rated_kwh
   - usable_bat_kwh = (max_soc - min_soc)/100 * bat_rated_kwh

3. Decision:
   - If now is in the "low-PV window" before predicted high-PV tomorrow AND
     current_bat_kwh < usable_bat_kwh * 0.5 → schedule grid-charge window
       power = min(manager_max_charge_w, allowed by snapshot.charg_flag)
       cd_time = 60 * 5  (re-applied every 60s — see protocol § 4.9)
       mode = Passive (positive power = discharge in protocol — for charging we send negative power)

   - Otherwise → ES.SetMode(Auto). Let native handle.

4. Apply deadband + min_dwell:
   - If last decision was the same and we've been in it < min_dwell → no-op.
   - If the new SOC delta vs target is within deadband → no-op.
```

The exact decision tree is intentionally simple in v2.0 — the hardener iteration will refine.

### Safety

- Every write to the device passes through a `_safe_set_mode()` wrapper that re-checks the
  envelope (snapshot recency, SOC bounds, power caps) and refuses to write outside it.
- If `_safe_set_mode()` refuses, it falls back to `ES.SetMode(Auto)` and logs an error.
- The manager exposes a diagnostic sensor `manager_state` (string: `idle`, `charging`,
  `discharging`, `failsafe`, `disabled`) for visibility in HA.

---

## 7. Entity model — quick map

| Platform | Entity                          | Unit | Device class | State class       |
|----------|---------------------------------|------|--------------|-------------------|
| sensor   | `soc`                           | %    | battery      | measurement       |
| sensor   | `battery_power`                 | W    | power        | measurement       |
| sensor   | `charge_power`                  | W    | power        | measurement       |
| sensor   | `discharge_power`               | W    | power        | measurement       |
| sensor   | `charge_energy`                 | kWh  | energy       | total_increasing  |
| sensor   | `discharge_energy`              | kWh  | energy       | total_increasing  |
| sensor   | `battery_temp`                  | °C   | temperature  | measurement       |
| sensor   | `battery_remaining_capacity`    | kWh  | energy_storage | measurement     |
| sensor   | `battery_rated_capacity`        | kWh  | energy_storage | measurement     |
| sensor   | `ongrid_power`                  | W    | power        | measurement       |
| sensor   | `offgrid_power`                 | W    | power        | measurement       |
| sensor   | `pv_power`                      | W    | power        | measurement       |
| sensor   | `total_pv_energy`               | kWh  | energy       | total_increasing  |
| sensor   | `total_grid_input_energy`       | kWh  | energy       | total_increasing  |
| sensor   | `total_grid_output_energy`      | kWh  | energy       | total_increasing  |
| sensor   | `total_load_energy`             | kWh  | energy       | total_increasing  |
| sensor   | `ct_total_power`                | W    | power        | measurement       |
| sensor   | `rssi` *(diagnostic)*           | dBm  | signal_strength | measurement    |
| sensor   | `last_seen` *(diagnostic)*      | —    | timestamp    | —                 |
| sensor   | `firmware_version` *(diagnostic)* | —  | —            | —                 |
| sensor   | `manager_state` *(diagnostic)*  | —    | enum         | —                 |
| select   | `operating_mode`                | —    | —            | —                 |
| switch   | `manager_enable`                | —    | —            | —                 |
| switch   | `panel_led`                     | —    | —            | —                 |
| switch   | `ble_advertising`               | —    | —            | —                 |
| number   | `passive_power_w` *(setpoint)*  | W    | power        | —                 |
| number   | `passive_duration_s`            | s    | duration     | —                 |
| number   | `dod`                           | %    | —            | —                 |
| number   | `manager_min_soc`               | %    | battery      | —                 |
| number   | `manager_max_soc`               | %    | battery      | —                 |
| number   | `manager_max_charge_w`          | W    | power        | —                 |
| number   | `manager_max_discharge_w`       | W    | power        | —                 |
| button   | `apply_passive_now`             | —    | —            | —                 |

All entities share a single `DeviceInfo` keyed on `ble_mac` so they group under one device in HA.

---

## 8. Services

```yaml
# services.yaml
set_passive:
  name: Set passive setpoint
  description: Apply a Passive-mode power setpoint with a countdown.
  fields:
    config_entry_id:
      required: true
      selector:
        config_entry: {integration: marstek_maestro}
    power_w:
      required: true
      description: "Setpoint in W. Sign per protocol.md §3."
      selector:
        number: {min: -2500, max: 2500, step: 1, mode: box}
    duration_s:
      required: true
      description: "Countdown after which the setpoint expires."
      selector:
        number: {min: 1, max: 3600, step: 1, mode: box, unit_of_measurement: s}
```

---

## 9. Threading / event-loop model

- Everything runs on the HA event loop. No worker threads.
- `MarstekClient` socket I/O via `asyncio.DatagramProtocol` — no blocking calls.
- The coordinator's `_async_update_data()` awaits `client.call()` directly.
- The energy manager runs as a background task started in `async_setup_entry`, cancelled in
  `async_unload_entry`. It listens on coordinator updates via
  `coordinator.async_add_listener()`.

---

## 10. Reload + unload contract

- `async_unload_entry`:
  1. Cancel the energy-manager task.
  2. Unsubscribe from the forecast entity.
  3. Set device back to `Auto` (best-effort, swallow errors — the device may be unreachable).
  4. `client.aclose()` — release the UDP socket.
  5. Unload platforms.
- `async_reload_entry`: stock HA pattern.

---

## 11. Open architectural questions (future iterations)

- Multi-battery (Q003 extension): one coordinator per device, single integration entry list.
- Adding TOU/peak-shaving back: composition with the forecast scheduler (priority queue).
- Persisting energy counters across reinstalls (currently survives HA restart via RestoreEntity,
  but not deletion of the entry). Probably acceptable.
