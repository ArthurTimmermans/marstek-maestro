"""Tests for the coordinator's normalisation + energy integration.

These tests don't spin up Home Assistant — they exercise the pure-data
methods (_normalise, _decide_quirk, _integrate_energy) directly so the
acceptance criteria for Wh-quirk and Riemann integration can be verified
without the HA test harness.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.marstek_maestro import coordinator as coord_module
from custom_components.marstek_maestro.const import Mode


def _make_coordinator_stub(quirk_setting: str = "auto") -> coord_module.MarstekCoordinator:
    """Build a coordinator without going through DataUpdateCoordinator.__init__.

    We bypass HA wiring; only the normalisation + integration code is exercised.
    """
    obj = coord_module.MarstekCoordinator.__new__(coord_module.MarstekCoordinator)
    obj._tick = 0
    obj._last_integration_at = None
    obj._charge_kwh = 0.0
    obj._discharge_kwh = 0.0
    obj._device_meta = {"device": "VenusE", "ver": 148, "ble_mac": "0011223344aa", "ip": "127.0.0.1", "wifi_mac": "wm", "wifi_name": "n"}
    obj._quirk_setting = quirk_setting
    obj._quirk_active = False
    obj._quirk_decided = False
    return obj


# --- Normalisation: sign convention & coercion ---


def test_sign_convention_charge_positive() -> None:
    c = _make_coordinator_stub()
    snap = c._normalise(
        bat={"soc": 80, "rated_capacity": 5120, "bat_capacity": 4096, "bat_temp": 20.0, "charg_flag": True, "dischrg_flag": True},
        es_status={"bat_power": 800, "pv_power": 0, "ongrid_power": 0, "offgrid_power": 0,
                   "total_pv_energy": 0, "total_grid_input_energy": 0, "total_grid_output_energy": 0, "total_load_energy": 0},
        es_mode={"mode": "Auto", "input_energy": 0, "output_energy": 0},
        wifi=None, ble=None,
    )
    assert snap.battery_power_w == 800
    assert snap.charge_power_w == 800
    assert snap.discharge_power_w == 0
    assert snap.soc_pct == 80


def test_sign_convention_discharge_negative() -> None:
    c = _make_coordinator_stub()
    snap = c._normalise(
        bat={"soc": 50, "rated_capacity": 5120, "bat_capacity": 2560},
        es_status={"bat_power": -500},
        es_mode={"mode": "Auto"},
        wifi=None, ble=None,
    )
    assert snap.battery_power_w == -500
    assert snap.charge_power_w == 0
    assert snap.discharge_power_w == 500


def test_soc_string_coerced_to_float() -> None:
    """Spec lists soc as string; some firmware returns number — coerce both."""
    c = _make_coordinator_stub()
    snap = c._normalise(
        bat={"soc": "82.5", "rated_capacity": 5120},
        es_status={"bat_power": 0},
        es_mode={"mode": "Auto"},
        wifi=None, ble=None,
    )
    assert snap.soc_pct == 82.5


def test_mode_numeric_fallback() -> None:
    """If firmware returns mode as int per spec types, map defensively."""
    c = _make_coordinator_stub()
    snap = c._normalise(
        bat={"soc": 80, "rated_capacity": 5120},
        es_status={"bat_power": 0},
        es_mode={"mode": 3},  # 3 = Passive in our defensive map
        wifi=None, ble=None,
    )
    assert snap.mode == Mode.PASSIVE


# --- Wh-quirk detection & application ---


def test_quirk_auto_detects_kwh_as_wh() -> None:
    c = _make_coordinator_stub(quirk_setting="auto")
    snap = c._normalise(
        bat={"soc": 80, "rated_capacity": 5.12, "bat_capacity": 4.0},  # quirky
        es_status={"bat_power": 0, "total_pv_energy": 10, "total_grid_input_energy": 5,
                   "total_grid_output_energy": 3, "total_load_energy": 2},
        es_mode={"mode": "Auto", "input_energy": 1000, "output_energy": 500},
        wifi=None, ble=None,
    )
    assert c._quirk_active is True
    # rated_capacity 5.12 (kWh-as-Wh) × 1000 / 1000 → 5.12 kWh
    assert snap.bat_rated_kwh == pytest.approx(5.12)
    # bat_capacity 4 × 1000 / 1000 → 4 kWh
    assert snap.bat_remaining_kwh == pytest.approx(4.0)
    # ES totals also multiplied
    assert snap.total_pv_energy_kwh == pytest.approx(10.0)
    # ES.GetMode input_energy = 1000 × 0.1 × 1000 / 1000 = 100 kWh
    assert snap.ct_input_energy_kwh == pytest.approx(100.0)


def test_quirk_auto_leaves_correct_wh_alone() -> None:
    c = _make_coordinator_stub(quirk_setting="auto")
    snap = c._normalise(
        bat={"soc": 80, "rated_capacity": 5120, "bat_capacity": 4096},
        es_status={"bat_power": 0, "total_pv_energy": 10000, "total_grid_input_energy": 5000,
                   "total_grid_output_energy": 3000, "total_load_energy": 2000},
        es_mode={"mode": "Auto", "input_energy": 30863, "output_energy": 44875},
        wifi=None, ble=None,
    )
    assert c._quirk_active is False
    assert snap.bat_rated_kwh == pytest.approx(5.12)
    assert snap.total_pv_energy_kwh == pytest.approx(10.0)
    # 30863 × 0.1 / 1000 = 3.0863 kWh
    assert snap.ct_input_energy_kwh == pytest.approx(3.0863)


def test_quirk_force_wh() -> None:
    """Even with a tiny rated_capacity, 'wh' setting refuses to apply the multiplier."""
    c = _make_coordinator_stub(quirk_setting="wh")
    snap = c._normalise(
        bat={"soc": 80, "rated_capacity": 5.12},
        es_status={"bat_power": 0},
        es_mode={"mode": "Auto"},
        wifi=None, ble=None,
    )
    assert c._quirk_active is False
    assert snap.bat_rated_kwh == pytest.approx(5.12 / 1000)


def test_quirk_force_kwh() -> None:
    """'kwh' setting always multiplies."""
    c = _make_coordinator_stub(quirk_setting="kwh")
    snap = c._normalise(
        bat={"soc": 80, "rated_capacity": 5120},
        es_status={"bat_power": 0},
        es_mode={"mode": "Auto"},
        wifi=None, ble=None,
    )
    assert c._quirk_active is True
    assert snap.bat_rated_kwh == pytest.approx(5120.0)  # 5120 × 1000 / 1000


# --- ES.GetMode input/output_energy × 0.1 scaling ---


def test_es_get_mode_energy_scaling() -> None:
    """input_energy × 0.1 (protocol §4.3), then Wh → kWh."""
    c = _make_coordinator_stub(quirk_setting="wh")
    snap = c._normalise(
        bat={"soc": 80, "rated_capacity": 5120},
        es_status={"bat_power": 0},
        es_mode={"mode": "Auto", "input_energy": 30863, "output_energy": 44875},
        wifi=None, ble=None,
    )
    assert snap.ct_input_energy_kwh == pytest.approx(30863 * 0.1 / 1000)
    assert snap.ct_output_energy_kwh == pytest.approx(44875 * 0.1 / 1000)


# --- Riemann integration ---


def _integrate_for_minutes(c, power_w: float, minutes: float, *, start: datetime | None = None) -> datetime:
    """Simulate `minutes` of constant `power_w` in 60-second ticks."""
    now = start or datetime(2026, 6, 7, 12, 0, 0, tzinfo=timezone.utc)
    ticks = max(1, int(minutes))
    for i in range(ticks + 1):
        snap = c._normalise(
            bat={"soc": 50, "rated_capacity": 5120},
            es_status={"bat_power": power_w},
            es_mode={"mode": "Auto"},
            wifi=None, ble=None,
        )
        snap.last_seen = now + timedelta(minutes=i)
        c._integrate_energy(snap)
    return now + timedelta(minutes=ticks)


def test_integration_constant_charge_1h() -> None:
    """C-06: +1000W for 60 min → +1.0 kWh charge, 0 kWh discharge."""
    c = _make_coordinator_stub(quirk_setting="wh")
    _integrate_for_minutes(c, 1000, 60)
    assert c._charge_kwh == pytest.approx(1.0, abs=0.01)
    assert c._discharge_kwh == pytest.approx(0.0, abs=0.001)


def test_integration_alternating_sign() -> None:
    """C-07: +1000W for 30 min, then -1000W for 30 min → 0.5 + 0.5."""
    c = _make_coordinator_stub(quirk_setting="wh")
    end = _integrate_for_minutes(c, 1000, 30)
    _integrate_for_minutes(c, -1000, 30, start=end)
    assert c._charge_kwh == pytest.approx(0.5, abs=0.01)
    assert c._discharge_kwh == pytest.approx(0.5, abs=0.01)


def test_integration_skips_huge_gap() -> None:
    """C-09: an HA-outage-sized gap does NOT integrate (no spurious counts)."""
    c = _make_coordinator_stub(quirk_setting="wh")
    t0 = datetime(2026, 6, 7, 12, 0, 0, tzinfo=timezone.utc)
    snap1 = c._normalise(
        bat={"soc": 80, "rated_capacity": 5120},
        es_status={"bat_power": 1000},
        es_mode={"mode": "Auto"},
        wifi=None, ble=None,
    )
    snap1.last_seen = t0
    c._integrate_energy(snap1)
    # 2 hours later — outside _MAX_INTEGRATION_GAP (1h).
    snap2 = c._normalise(
        bat={"soc": 80, "rated_capacity": 5120},
        es_status={"bat_power": 1000},
        es_mode={"mode": "Auto"},
        wifi=None, ble=None,
    )
    snap2.last_seen = t0 + timedelta(hours=2)
    c._integrate_energy(snap2)
    # First tick can't integrate (no prior sample). Second tick's 2h gap is
    # discarded as a discontinuity. Net: zero.
    assert c._charge_kwh == pytest.approx(0.0)


def test_restore_seeds_accumulators() -> None:
    """C-08: restore values from RestoreEntity seed the integrators."""
    c = _make_coordinator_stub(quirk_setting="wh")
    c.restore_charge_energy(2.5)
    c.restore_discharge_energy(1.1)
    # Should never go backwards.
    c.restore_charge_energy(1.0)
    assert c._charge_kwh == 2.5
    assert c._discharge_kwh == 1.1
