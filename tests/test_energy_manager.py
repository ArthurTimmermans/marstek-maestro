"""Tests for the pure decision logic of the energy manager.

We bypass HA wiring entirely — these tests exercise `_decide` and the deadband
logic in `_apply` by directly populating coordinator snapshots and option
defaults. The HA-coupled paths (state-change subscriptions, `async_added_to_hass`,
service calls) are covered later by integration-level tests.
"""

from __future__ import annotations

from datetime import timezone, datetime, timedelta

import pytest

from custom_components.marstek_maestro.const import Mode
from custom_components.marstek_maestro.coordinator import MarstekSnapshot
from custom_components.marstek_maestro.energy_manager import (
    MarstekEnergyManager,
    _Options,
)


def _make_manager() -> MarstekEnergyManager:
    obj = MarstekEnergyManager.__new__(MarstekEnergyManager)
    obj.hass = None  # type: ignore[assignment]
    obj.entry = None  # type: ignore[assignment]
    obj.coordinator = None  # type: ignore[assignment]
    obj.client = None  # type: ignore[assignment]
    obj._enabled = True
    obj._state = "idle"
    obj._last_decision = None
    obj._last_decision_at = None
    obj._last_applied_at = None
    obj._unsub_coord = None
    obj._unsub_forecast = None
    obj._forecast_kwh = None
    obj._forecast_at = None
    return obj


def _opts(**overrides) -> _Options:
    base = dict(
        min_soc=20,
        max_soc=95,
        max_charge_w=2500,
        max_discharge_w=2500,
        stale_timeout_s=300,
        deadband_kwh=0.5,
        min_dwell_s=600,
    )
    base.update(overrides)
    return _Options(**base)


def _snapshot(*, soc: float, rated_kwh: float = 5.12) -> MarstekSnapshot:
    s = MarstekSnapshot()
    s.soc_pct = soc
    s.bat_rated_kwh = rated_kwh
    s.last_seen = datetime(2026, 6, 7, 12, 0, 0, tzinfo=timezone.utc)
    return s


def test_decide_no_forecast_returns_auto() -> None:
    """Without a forecast value we should default to Auto."""
    mgr = _make_manager()
    decision = mgr._decide(_snapshot(soc=50), _opts())
    assert decision.mode == Mode.AUTO


def test_decide_surplus_returns_auto() -> None:
    """High SOC + plentiful forecast → Auto (let native handle)."""
    mgr = _make_manager()
    mgr._forecast_kwh = 20.0  # generous PV forecast
    snap = _snapshot(soc=80, rated_kwh=5.12)
    decision = mgr._decide(snap, _opts())
    assert decision.mode == Mode.AUTO


def test_decide_shortfall_schedules_charge_window() -> None:
    """Low SOC + dim forecast → schedule a charge window via Passive (negative power)."""
    mgr = _make_manager()
    mgr._forecast_kwh = 0.1  # nearly no PV
    snap = _snapshot(soc=20, rated_kwh=5.12)
    decision = mgr._decide(snap, _opts(deadband_kwh=0.1))
    assert decision.mode == Mode.PASSIVE
    assert decision.passive_power_w < 0  # negative = charge
    assert decision.passive_duration_s > 0


def test_decide_within_deadband_returns_auto() -> None:
    """Shortfall smaller than deadband → don't act."""
    mgr = _make_manager()
    # Pick numbers so shortfall ≈ 0.2 kWh, well inside default 0.5 deadband.
    mgr._forecast_kwh = 5.0
    snap = _snapshot(soc=85, rated_kwh=5.12)
    decision = mgr._decide(snap, _opts(deadband_kwh=0.5))
    assert decision.mode == Mode.AUTO


@pytest.mark.asyncio
async def test_apply_clips_charge_power_to_cap() -> None:
    """Power decision exceeding cap is clipped, not refused."""
    mgr = _make_manager()
    sent: list = []

    async def fake_safe_set_mode(mode, cfg, *, reason):
        sent.append((mode, cfg, reason))
        return True

    mgr._safe_set_mode = fake_safe_set_mode  # type: ignore[assignment]

    # Inject a snapshot we'd otherwise read from coordinator.data
    class _Coord:
        data = _snapshot(soc=50, rated_kwh=5.12)

    mgr.coordinator = _Coord()  # type: ignore[assignment]

    from custom_components.marstek_maestro.energy_manager import _Decision

    decision = _Decision(
        Mode.PASSIVE, passive_power_w=-9999, passive_duration_s=120, reason="test"
    )
    await mgr._apply(decision, _opts(max_charge_w=2500))

    assert len(sent) == 1
    mode, cfg, _reason = sent[0]
    assert mode == Mode.PASSIVE
    assert cfg["power"] == -2500  # clipped


@pytest.mark.asyncio
async def test_apply_refuses_charge_at_or_above_max_soc() -> None:
    """SOC at the upper bound → don't charge; fall back to Auto."""
    mgr = _make_manager()
    sent: list = []

    async def fake_safe_set_mode(mode, cfg, *, reason):
        sent.append((mode, cfg, reason))
        return True

    mgr._safe_set_mode = fake_safe_set_mode  # type: ignore[assignment]

    class _Coord:
        data = _snapshot(soc=95, rated_kwh=5.12)

    mgr.coordinator = _Coord()  # type: ignore[assignment]

    from custom_components.marstek_maestro.energy_manager import _Decision

    decision = _Decision(
        Mode.PASSIVE, passive_power_w=-2000, passive_duration_s=120, reason="charge"
    )
    await mgr._apply(decision, _opts(max_soc=95))

    assert sent[0][0] == Mode.AUTO


@pytest.mark.asyncio
async def test_apply_min_dwell_holds_decision() -> None:
    """Within min-dwell of a recent decision, mode flips are suppressed."""
    mgr = _make_manager()
    sent: list = []

    async def fake_safe_set_mode(mode, cfg, *, reason):
        sent.append((mode, cfg, reason))
        return True

    mgr._safe_set_mode = fake_safe_set_mode  # type: ignore[assignment]

    class _Coord:
        data = _snapshot(soc=50, rated_kwh=5.12)

    mgr.coordinator = _Coord()  # type: ignore[assignment]

    # Simulate a recent PASSIVE decision.
    from custom_components.marstek_maestro.energy_manager import _Decision
    from homeassistant.util import dt as dt_util

    mgr._last_decision = _Decision(Mode.PASSIVE, passive_power_w=-1000, passive_duration_s=120)
    mgr._last_decision_at = dt_util.utcnow() - timedelta(seconds=30)  # very recent
    mgr._last_applied_at = mgr._last_decision_at

    # New decision wants to switch to AUTO — should be suppressed by min-dwell.
    new_decision = _Decision(Mode.AUTO, reason="now auto")
    await mgr._apply(new_decision, _opts(min_dwell_s=600))

    assert sent == [], "min-dwell should have suppressed the mode flip"
