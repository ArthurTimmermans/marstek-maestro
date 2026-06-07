# Project Brief — Marstek Maestro

> Status: **draft** · Owner: Arthur · Last updated: 2026-06-07
> Companion doc: `01-open-questions.md` (decision register, Q001–Q030)

---

## 1. Name (proposed)

**`marstek-maestro`** — Home Assistant domain `marstek_maestro`.

*Tagline:* Local-first monitoring, control, and energy management for Marstek
Venus batteries — over Wi-Fi, no cloud, no Modbus.

The "maestro" metaphor frames the long-term goal: not just *reading* the
battery, but *conducting* it (and the grid) — the energy-manager layer that
the only full alternative (ffunes) gives you solely over Modbus/Ethernet.

Alternatives if you don't like it: `marstek-conductor`, `marstek-local-em`.
Final choice is **Q022** — nothing downstream depends on it yet.
(Note: deliberately avoids colliding with jaapp's `marstek_local_api` domain.)

---

## 2. Why this exists (problem statement)

On the Venus E v3, the two existing HA paths each fall short:

- **jaapp/ha-marstek-local-api** — works over Wi-Fi (UDP Open API), but exposes
  no cumulative charge/discharge **energy** sensors, and no control layer.
- **ffunes/Marstek-Venus-Energy-Manager** — full energy management (zero-export
  PD controller, predictive charging), but Modbus TCP **only over Ethernet**.

We already have both halves of a Wi-Fi energy manager working: grid power from
the HomeWizard P1 local API, and battery actuation via the UDP `set_passive_mode`
call. This project unifies them: a clean local integration **plus** an optional
energy-manager controller, entirely over Wi-Fi.

**Differentiator:** full energy management for Marstek Venus over Wi-Fi.

---

## 3. Scope

Staged (see Q001):

**v1 — Integration**
- Local UDP Open API client (Wi-Fi), serialized + resilient.
- Telemetry entities incl. proper charge/discharge **energy** (Energy dashboard
  works with zero manual helpers).
- Basic controls (mode, passive setpoint).

**v2 — Energy Manager (optional, see Q002)**
- Zero-export / self-consumption PD controller driven by a grid sensor.
- Predictive / time-of-use / peak-shaving charging.
- Safety envelope + failsafe.

**Non-goals (explicit)**
- Marstek **cloud** API.
- **Modbus / Ethernet** transport (the whole point is Wi-Fi).
- Re-implementing the HomeWizard P1 reader — we consume the existing HA
  HomeWizard integration's sensor instead (Q020).

---

## 4. Architecture at a glance

```
                 ┌─────────────────────────────────────────┐
                 │            marstek_maestro (HA)           │
   UDP JSON-RPC  │  api.py  ─►  coordinator.py  ─►  entities │
  (Wi-Fi, :PORT) │  (async DatagramProtocol, serialized)     │
 ◄───────────────┤                                           │
 Marstek Venus   │  energy_manager (v2): PD loop             │
                 │     reads grid sensor ──► set_passive_mode │
                 └─────────────────┬─────────────────────────┘
                                   │ consumes
                          existing HA HomeWizard P1 sensor
                          (active_power_w, over Wi-Fi)
```

Two carry-over rules from debugging that are **non-negotiable** in `api.py`:
1. **Source port must equal destination port** (the reason it works over Wi-Fi).
2. **One in-flight request at a time**, with retry + back-off (the device
   silently drops packets and rejects concurrent calls).

---

## 5. Tech stack

- Python (current HA-bundled version), `asyncio`.
- Home Assistant custom component (`config_flow`, `DataUpdateCoordinator`).
- HACS for distribution.
- `pytest` + a mock-UDP "battery" fixture for tests.
- GitHub Actions: hassfest + HACS validation + pytest (Q030).

---

## 6. Agent team (for the Claude Code workflow)

Roles mapped to your existing `project-architect` skills/commands.

| Role | Responsibility | Maps to |
| --- | --- | --- |
| **Architect** | Owns `/docs` (architecture, protocol, acceptance). Decomposes work into small, reversible tasks with acceptance criteria. | `/plan-and-execute` (reversible-planning) |
| **Implementer** | Builds one task at a time to its acceptance criteria; smallest viable diff. | — |
| **Protocol Steward** | Guards fidelity to the Marstek Open API contract — same-port binding, serialization, retries, firmware quirks. Owns `api.py` + `protocol.md`. | — |
| **Hardener** | Edge cases + tests: UDP timeouts, dropped/partial packets, Wh/kWh 1000× bug, restart-restore, controller failsafe. | `/harden-code` (code-hardener — tuned for Angular/Node but generalises; here Python/HA) |
| **Docs Auditor** | Keeps `/docs` ↔ code in sync; classifies drift before each release. | `/audit-docs` (docs-auditor) |

---

## 7. How we work

- **Docs-first.** `/docs` is the source of truth. Seed it before code:
  - `protocol.md` — Open API contract distilled from `MarstekDeviceOpenApi.pdf`
    (methods, fields, the same-port quirk, the firmware-quirk list).
  - `architecture.md` — component layout (section 4) + energy-accumulation design.
  - `acceptance.md` — concrete, testable criteria.
- **Seed assets already in hand:** `marstek.py` (working sync UDP client → port to
  async `api.py`), the Open API PDF, and the quirk list from jaapp's README.
- Answer the **Q-register** first (`01-open-questions.md`); the architect then
  decomposes against settled decisions.