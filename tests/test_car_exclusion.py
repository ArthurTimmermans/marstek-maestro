"""Tests for the car-exclusion controller's decision logic.

Bypasses HA wiring: we drive `_evaluate` directly with a fake coordinator,
a fake client that records Passive/Auto writes, and a fake `hass.states`
returning scripted car/grid sensor values.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.marstek_maestro.car_exclusion import CarExclusionController
from custom_components.marstek_maestro.const import (
    CAR_EXCL_CONTROLLING,
    CAR_EXCL_FAILSAFE,
    CAR_EXCL_IDLE,
    CONF_CAR_POWER_ENTITY,
    CONF_CAR_THRESHOLD_W,
    CONF_GRID_POWER_ENTITY,
    CONF_MANAGER_MAX_DISCHARGE_W,
    CONF_MANAGER_MIN_SOC,
    CONF_MANAGER_STALE_TIMEOUT_S,
    Mode,
)
from custom_components.marstek_maestro.coordinator import MarstekSnapshot


class _FakeState:
    def __init__(self, value) -> None:
        self.state = value


class _FakeStates:
    def __init__(self, values: dict[str, object]) -> None:
        self._values = values

    def get(self, entity_id: str):
        v = self._values.get(entity_id)
        if v is None:
            return None
        return _FakeState(v)


class _FakeHass:
    def __init__(self, states: dict[str, object]) -> None:
        self.states = _FakeStates(states)


class _FakeCoordinator:
    def __init__(self, snap: MarstekSnapshot) -> None:
        self.data = snap
        self.car_exclusion_active = False


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[Mode, dict]] = []

    async def es_set_mode(self, mode: Mode, cfg: dict) -> bool:
        self.calls.append((mode, cfg))
        return True


class _FakeEntry:
    def __init__(self, options: dict) -> None:
        self.options = options


def _snapshot(*, soc: float, discharge_w: float = 0.0) -> MarstekSnapshot:
    s = MarstekSnapshot()
    s.soc_pct = soc
    s.discharge_power_w = discharge_w
    s.last_seen = dt_util.utcnow()  # fresh, so the staleness guard passes
    return s


def _make_controller(
    *,
    car: object,
    grid: object,
    soc: float = 60.0,
    discharge_w: float = 0.0,
    threshold: int = 100,
    options_extra: dict | None = None,
) -> tuple[CarExclusionController, _FakeClient, _FakeCoordinator]:
    car_entity = "sensor.car_power"
    grid_entity = "sensor.grid_power"
    states: dict[str, object] = {}
    if car is not None:
        states[car_entity] = car
    if grid is not None:
        states[grid_entity] = grid
    options = {
        CONF_CAR_POWER_ENTITY: car_entity,
        CONF_GRID_POWER_ENTITY: grid_entity,
        CONF_CAR_THRESHOLD_W: threshold,
        CONF_MANAGER_MIN_SOC: 20,
        CONF_MANAGER_MAX_DISCHARGE_W: 2500,
        CONF_MANAGER_STALE_TIMEOUT_S: 300,
    }
    if options_extra:
        options.update(options_extra)

    snap = _snapshot(soc=soc, discharge_w=discharge_w)
    coordinator = _FakeCoordinator(snap)
    client = _FakeClient()

    obj = CarExclusionController.__new__(CarExclusionController)
    obj.hass = _FakeHass(states)
    obj.entry = _FakeEntry(options)
    obj.coordinator = coordinator
    obj.client = client
    obj._enabled = True
    obj._state = CAR_EXCL_IDLE
    obj._setpoint_w = 0.0
    obj._last_write_at = None
    obj._unsub_coord = None
    obj._unsub_car = None
    return obj, client, coordinator


@pytest.mark.asyncio
async def test_idle_when_car_not_charging() -> None:
    """Car below threshold -> stay in native Auto, no takeover."""
    ctrl, client, coord = _make_controller(car=10, grid=0, threshold=100)
    await ctrl._evaluate()
    assert coord.car_exclusion_active is False
    assert ctrl.state == CAR_EXCL_IDLE
    assert client.calls == []  # nothing written; native mode untouched


@pytest.mark.asyncio
async def test_engages_and_seeds_setpoint_from_discharge_minus_car() -> None:
    """On engage, seed = current discharge - car, then send Passive discharge."""
    # Battery currently discharging 1500 W (house 1300 + car 200), car = 200.
    ctrl, client, coord = _make_controller(
        car=200, grid=0, soc=60, discharge_w=1500, threshold=100
    )
    await ctrl._evaluate()
    assert coord.car_exclusion_active is True
    assert ctrl.state == CAR_EXCL_CONTROLLING
    assert len(client.calls) == 1
    mode, cfg = client.calls[0]
    assert mode == Mode.PASSIVE
    # seed = 1500 - 200 = 1300; grid=0 so error = 0-200 = -200, desired = 1300 + 0.7*(-200) = 1160
    assert cfg["power"] == pytest.approx(1160, abs=1)
    assert cfg["cd_time"] > 0


@pytest.mark.asyncio
async def test_feedback_increases_discharge_when_grid_exceeds_car() -> None:
    """Grid importing more than the car needs -> battery should discharge more."""
    ctrl, client, coord = _make_controller(car=200, grid=600, soc=60, discharge_w=0)
    coord.car_exclusion_active = True  # already engaged
    ctrl._setpoint_w = 800.0
    ctrl._last_write_at = None  # force a write
    await ctrl._evaluate()
    mode, cfg = client.calls[-1]
    assert mode == Mode.PASSIVE
    # error = 600 - 200 = 400; desired = 800 + 0.7*400 = 1080
    assert cfg["power"] == pytest.approx(1080, abs=1)


@pytest.mark.asyncio
async def test_pauses_at_min_soc() -> None:
    """At/below min SOC, pause the battery (Passive 0) so the grid covers all."""
    ctrl, client, coord = _make_controller(car=2000, grid=0, soc=20, discharge_w=0)
    await ctrl._evaluate()
    mode, cfg = client.calls[-1]
    assert mode == Mode.PASSIVE
    assert cfg["power"] == 0


@pytest.mark.asyncio
async def test_grid_unavailable_while_charging_pauses() -> None:
    """Charging but grid sensor missing -> pause battery (don't feed the car)."""
    ctrl, client, coord = _make_controller(car=2000, grid=None, soc=60)
    await ctrl._evaluate()
    assert ctrl.state == CAR_EXCL_FAILSAFE
    mode, cfg = client.calls[-1]
    assert mode == Mode.PASSIVE
    assert cfg["power"] == 0


@pytest.mark.asyncio
async def test_car_sensor_unavailable_returns_to_auto() -> None:
    """Car sensor missing -> hand control back to Auto (feature can't function)."""
    ctrl, client, coord = _make_controller(car=None, grid=0, soc=60)
    coord.car_exclusion_active = True  # was controlling
    await ctrl._evaluate()
    assert ctrl.state == CAR_EXCL_FAILSAFE
    assert coord.car_exclusion_active is False
    assert client.calls[-1][0] == Mode.AUTO


@pytest.mark.asyncio
async def test_car_stops_returns_to_auto() -> None:
    """Car drops below the off-threshold -> return to native Auto."""
    ctrl, client, coord = _make_controller(car=10, grid=0, soc=60, threshold=100)
    coord.car_exclusion_active = True  # was controlling
    await ctrl._evaluate()
    assert coord.car_exclusion_active is False
    assert ctrl.state == CAR_EXCL_IDLE
    assert client.calls[-1][0] == Mode.AUTO


@pytest.mark.asyncio
async def test_stale_device_does_not_write() -> None:
    """Stale snapshot -> failsafe, no writes (cd_time reverts on the device)."""
    ctrl, client, coord = _make_controller(car=2000, grid=500, soc=60)
    # Make the snapshot ancient.
    coord.data.last_seen = dt_util.utcnow() - timedelta(hours=1)
    # Force "now" comparison by setting stale timeout small.
    ctrl.entry.options[CONF_MANAGER_STALE_TIMEOUT_S] = 1
    await ctrl._evaluate()
    assert ctrl.state == CAR_EXCL_FAILSAFE
    assert client.calls == []


@pytest.mark.asyncio
async def test_discharge_clamped_to_max() -> None:
    """Desired discharge above the cap is clamped."""
    ctrl, client, coord = _make_controller(
        car=200, grid=9000, soc=60, discharge_w=0,
        options_extra={CONF_MANAGER_MAX_DISCHARGE_W: 2500},
    )
    await ctrl._evaluate()
    mode, cfg = client.calls[-1]
    assert cfg["power"] == 2500  # clamped to max_discharge
