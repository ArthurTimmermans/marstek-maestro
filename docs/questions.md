# Open Questions — Marstek Maestro

> Status: **all decided** · Companion to `project.md`
> Each question has a **recommended default** so you can accept-or-override quickly.
> To answer: set **Decision** and flip **Status** to `decided`. Reference IDs
> (e.g. "per Q007") in Claude Code prompts and commits.

Legend — Status: `open` / `decided` / `deferred`

---

## A. Vision & Scope

### Q001 — Staging
**Question:** Ship the integration (v1) first and the energy-manager (v2) later, or build both together?
**Why it matters:** Determines the first milestone and the scaffold shape.
**Recommended:** Stage it — v1 integration, then v2 manager.
**Decision:** Build v1 + v2 together — overrides recommended. Status: `decided` (2026-06-07).

### Q002 — Is the energy-manager actually a goal?
**Question:** The battery already does native self-consumption with the paired P1. What's the delta we're adding — predictive charging, time-of-use, peak-shaving, load exclusion?
**Why it matters:** If native self-consumption is "good enough", v2 may not be worth it; if not, it's the whole reason to build.
**Recommended:** Yes — target predictive/TOU/peak-shaving as the delta; let native handle the baseline self-consumption.
**Decision:** Predictive charging ONLY (forecast-driven). TOU and peak-shaving explicitly out of scope. Status: `decided` (2026-06-07).

### Q003 — Multi-battery
**Question:** Single-battery only for v1, or multi-battery from the start?
**Why it matters:** Affects the data model and config flow.
**Recommended:** Single-battery v1; design the data model so multi can be added without rework.
**Decision:** Accepted recommendation — single-battery v1 with extensible data model. Status: `decided` (2026-06-07).

---

## B. Hardware & Firmware

### Q004 — Supported models
**Question:** Which models/firmware are officially supported (tier-1)?
**Recommended:** Venus E v3 / fw v148 as tier-1; v2 / A / D best-effort, community-tested.
**Decision:** Venus E v3 fw v148+ tier-1 only; other Venus variants community best-effort. Status: `decided` (2026-06-07).

### Q005 — Firmware floor & graceful degradation
**Question:** Minimum firmware, and how to behave when a method is unsupported (e.g. `ES.GetStatus` is flaky on some v3 firmwares)?
**Recommended:** Require v148+ for full support; detect unsupported/missing methods, degrade gracefully, log clearly.
**Decision:** Hard-require v148+; refuse to load on older firmware — overrides graceful degradation. Status: `decided` (2026-06-07).

### Q006 — Wh-vs-kWh 1000× quirk
**Question:** How to handle firmwares that report energy/capacity in Wh instead of kWh (values 1000× off)?
**Recommended:** Auto-detect via plausibility check, with a config override; normalize in one central place.
**Decision:** Accepted recommendation — auto-detect + config override, normalized centrally. Status: `decided` (2026-06-07).

---

## C. Transport & Protocol

### Q007 — Non-negotiables carry-over
**Question:** Enforce source-port == dest-port binding and single-in-flight request with retry/back-off?
**Why it matters:** These are the reasons it works over Wi-Fi at all.
**Recommended:** Yes — mandatory; encode in `protocol.md` and cover with tests.
**Decision:** Accepted — mandatory, encoded in api.py + protocol.md + tests. Status: `decided` (2026-06-07).

### Q008 — Polling
**Question:** Default poll interval and tiered polling (fast for power, slow for wifi/device info)?
**Recommended:** 60s base; tier slow fields (5×/10×) like jaapp; never poll <60s (destabilises the device / CT link).
**Decision:** Accepted — 60s base, tier slow fields at 5×. Status: `decided` (2026-06-07).

### Q009 — Discovery
**Question:** mDNS, UDP broadcast (`Marstek.GetDevice`), or manual IP — which for v1?
**Recommended:** UDP broadcast discovery + manual IP fallback for v1.
**Decision:** Accepted — UDP broadcast + manual IP fallback. Status: `decided` (2026-06-07).

### Q010 — Async client design
**Question:** How to port the sync `marstek.py` to HA's async world?
**Recommended:** `asyncio` DatagramProtocol, one shared socket per device, requests serialized through a queue.
**Decision:** Accepted — asyncio.DatagramProtocol, shared socket per device, queue-serialized requests. Status: `decided` (2026-06-07).

### Q011 — Static IP requirement
**Question:** Document static-IP / DHCP-reservation as a hard requirement?
**Recommended:** Yes — state it as a requirement (pairing/polling break on IP change).
**Decision:** Accepted — hard requirement, documented in README and config flow. Status: `decided` (2026-06-07).

---

## D. Home Assistant Modeling

### Q012 — v1 entity set
**Question:** Which entities ship in v1?
**Recommended:** SOC; battery power (+ split in/out); charge/discharge **energy** (TOTAL_INCREASING); temperature; remaining + rated capacity; grid power; PV power; load energy; operating mode; diagnostics (last-seen, RSSI, firmware).
**Decision:** Accepted — full set per recommendation. Status: `decided` (2026-06-07).

### Q013 — Charge/discharge energy strategy
**Question:** Compute energy in-coordinator (Riemann integral of in/out power + `RestoreEntity`) so the Energy dashboard works out of the box, or leave it to user helpers?
**Recommended:** Compute in-coordinator as TOTAL_INCREASING kWh, restored across restarts.
**Decision:** Accepted — Riemann integral, TOTAL_INCREASING kWh, RestoreEntity. Status: `decided` (2026-06-07).

### Q014 — Controls in v1
**Question:** Which write controls to expose?
**Recommended:** Mode buttons (Auto/AI/Manual); passive setpoint (power W + duration) via service; optional charge/discharge helper switches. All writes guarded/validated.
**Decision:** Accepted — mode select + passive setpoint service + helper switches (manager_enable, passive_power). All validated. Status: `decided` (2026-06-07).

### Q015 — Power sign convention
**Question:** Positive = charge (into battery) or discharge?
**Recommended:** `battery_power` positive = charge; also expose explicit in/out sensors; document the Energy-dashboard mapping.
**Decision:** Accepted — positive = charge; split in/out sensors exposed alongside. Status: `decided` (2026-06-07).

---

## E. Energy Manager (only if Q002 = yes)

### Q016 — Control algorithm
**Question:** PD with deadband, full PID, or bang-bang? Default tuning?
**Recommended:** PD + deadband + minimum dwell time to prevent oscillation; conservative defaults, all tunable.
**Decision:** Accepted — but reframed: since Q002 narrowed scope to predictive charging only (no real-time PD against grid power), the algorithm is a forecast-driven **scheduler** with deadband + min dwell, not a closed-loop PD. Conservative defaults, all tunable. Status: `decided` (2026-06-07).

### Q017 — Coexistence with native self-consumption
**Question:** The controller uses Passive/Manual mode, which overrides the battery's native Auto self-consumption. How to arbitrate and hand control back?
**Recommended:** A "manager enable" switch; when disabled, return the battery to Auto (native). Document the mutual exclusivity prominently.
**Decision:** Accepted — `manager_enable` switch; disabling returns the device to Auto; mutual exclusivity documented in README and switch description. Status: `decided` (2026-06-07).

### Q018 — Safety envelope
**Question:** Min/max SOC, max charge/discharge power, and stale-data failsafe?
**Recommended:** All configurable; if grid data is older than N seconds, fail safe back to Auto mode.
**Decision:** Accepted — min_soc, max_soc, max_charge_w, max_discharge_w, stale_data_timeout_s all configurable; failsafe to Auto on stale data. Status: `decided` (2026-06-07).

### Q019 — Predictive inputs
**Question:** Solar-forecast and price sources for predictive charging?
**Recommended:** Pluggable HA sensors — Forecast.Solar/Solcast for PV; ENTSO-E / Nordpool / EPEX day-ahead for price (NL market).
**Decision:** Accepted — pluggable HA sensor entity_id for solar forecast (Forecast.Solar / Solcast / equivalent). Price source not needed since TOU is out of scope (Q002). Status: `decided` (2026-06-07).

---

## F. Grid & External Data

### Q020 — Grid power source
**Question:** Consume the existing official HA HomeWizard integration's sensor, or read the P1 API directly in our code?
**Recommended:** Consume the existing HA sensor — don't reinvent the P1 reader; take the grid sensor as a configurable `entity_id` input.
**Decision:** Accepted — **optional** grid_power_entity_id. Used for telemetry passthrough and safety-envelope sanity checks; manager works without it (forecast-only). Status: `decided` (2026-06-07).

### Q021 — Generic vs HomeWizard-specific inputs
**Question:** Make grid/forecast/price inputs generic entity selectors (any meter), or hard-wire HomeWizard?
**Recommended:** Generic entity selectors; HomeWizard is just the default. Widens compatibility for free.
**Decision:** Accepted — generic entity_id selectors; HomeWizard documented as the tested default. Status: `decided` (2026-06-07).

---

## G. Repo, Licensing & Distribution

### Q022 — Repo name & HA domain
**Question:** Confirm the name.
**Recommended:** `marstek-maestro` / domain `marstek_maestro`.
**Decision:** Accepted — repo `marstek-maestro`, HA domain `marstek_maestro`. Status: `decided` (2026-06-07).

### Q023 — License
**Question:** Which license?
**Why it matters:** ffunes is GPL-3.0; copying its code would bind you to GPL.
**Recommended:** Clean-room (Q024) → MIT or Apache-2.0 for flexibility.
**Decision:** MIT. Status: `decided` (2026-06-07).

### Q024 — Clean-room policy
**Question:** Build clean-room from the official Open API spec + your `marstek.py`, or reference jaapp/ffunes source?
**Recommended:** Clean-room from the spec PDF and your own code; reference others only for *behaviour*, not code.
**Decision:** Accepted — clean-room from the Marstek Open API spec (Rev 2.0). No reference to jaapp/ffunes source. Status: `decided` (2026-06-07).

### Q025 — Visibility
**Question:** Public OSS or private repo?
**Recommended:** Public.
**Decision:** Accepted — public from day one. Status: `decided` (2026-06-07).

### Q026 — Distribution
**Question:** HACS custom repo now; aim for HACS default inclusion later?
**Recommended:** Custom repo for v1; pursue default inclusion once stable.
**Decision:** Accepted — HACS custom repo for v1, pursue default inclusion once stable. Status: `decided` (2026-06-07).

### Q027 — Version targets
**Question:** Minimum Home Assistant and Python versions?
**Recommended:** Target current stable HA (2026.x) and its bundled Python.
**Decision:** Accepted — HA 2026.x + Python 3.13. Status: `decided` (2026-06-07).

---

## H. Workflow & Quality

### Q028 — Workflow adoption
**Question:** Adopt the docs-first `/docs` contract + your `project-architect` agents (`/plan-and-execute`, `/audit-docs`, `/harden-code`)?
**Recommended:** Yes — `/docs` is the source of truth; architect decomposes against settled Qs.
**Decision:** Accepted — docs-first; architect decomposes against this Q-register. Status: `decided` (2026-06-07).

### Q029 — Test strategy
**Question:** How do we test a flaky UDP device deterministically?
**Recommended:** A mock-UDP "battery" fixture + a CLI diagnostic tool like jaapp's `test_tool`.
**Decision:** Accepted — mock-UDP fixture (pytest) + standalone CLI diagnostic (`tools/marstek_probe.py`). Status: `decided` (2026-06-07).

### Q030 — CI
**Question:** What runs in CI?
**Recommended:** GitHub Actions — hassfest + HACS validation + pytest on PRs.
**Decision:** Accepted — GH Actions: hassfest + HACS validation + pytest on push/PR. Status: `decided` (2026-06-07).

---

## Answer log

| Q | Decision | Date |
| --- | --- | --- |
| Q001 | v1 + v2 together (overrode staged default) | 2026-06-07 |
| Q002 | Predictive charging only (no TOU, no peak-shaving) | 2026-06-07 |
| Q003 | Single-battery v1, extensible | 2026-06-07 |
| Q004 | Venus E v3 fw v148+ tier-1 only | 2026-06-07 |
| Q005 | Hard-require v148+ (overrode graceful degradation) | 2026-06-07 |
| Q006 | Auto-detect Wh/kWh quirk + config override | 2026-06-07 |
| Q007 | Same-port + serialized + retry mandatory | 2026-06-07 |
| Q008 | 60s base, tiered 5× | 2026-06-07 |
| Q009 | UDP broadcast + manual IP fallback | 2026-06-07 |
| Q010 | asyncio.DatagramProtocol, shared socket, queue-serialized | 2026-06-07 |
| Q011 | Static IP hard requirement | 2026-06-07 |
| Q012 | Full entity set per recommendation | 2026-06-07 |
| Q013 | Riemann integral, TOTAL_INCREASING kWh, restored | 2026-06-07 |
| Q014 | Mode select + passive setpoint service + helper switches | 2026-06-07 |
| Q015 | Positive = charge, split in/out sensors | 2026-06-07 |
| Q016 | Forecast-driven scheduler + deadband + min dwell (reframed from PD) | 2026-06-07 |
| Q017 | manager_enable switch, returns to Auto when off | 2026-06-07 |
| Q018 | All configurable, fail-safe to Auto on stale data | 2026-06-07 |
| Q019 | Pluggable HA sensor entity_id for solar forecast | 2026-06-07 |
| Q020 | Optional grid_power_entity_id | 2026-06-07 |
| Q021 | Generic entity selectors | 2026-06-07 |
| Q022 | `marstek-maestro` / `marstek_maestro` | 2026-06-07 |
| Q023 | MIT | 2026-06-07 |
| Q024 | Clean-room from spec PDF | 2026-06-07 |
| Q025 | Public from day one | 2026-06-07 |
| Q026 | HACS custom for v1, pursue default later | 2026-06-07 |
| Q027 | HA 2026.x + Python 3.13 | 2026-06-07 |
| Q028 | Docs-first + architect workflow | 2026-06-07 |
| Q029 | Mock-UDP fixture + CLI diagnostic | 2026-06-07 |
| Q030 | GH Actions: hassfest + HACS validation + pytest | 2026-06-07 |
