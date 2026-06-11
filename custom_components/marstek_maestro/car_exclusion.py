"""Car-exclusion controller — "battery covers the house, grid covers the car".

Opt-in via the `car_exclusion_enable` switch. While enabled it leaves the
battery in native self-consumption (Auto) until the car starts charging; then
it takes over with Passive mode and runs a small feedback loop so the **grid**
supplies the car and the **battery** supplies the rest of the house. When the
car stops charging (or the switch is turned off) it hands control back to Auto.

Control law (per evaluation):

    error = grid_import_w - car_power_w        # >0: grid pays more than the car
                                               #     needs -> battery under-supplies
                                               #     the house -> discharge more
    setpoint += GAIN * error                   # clamp to [0, max_discharge_w]

At steady state grid_import == car_power: the grid pays for exactly the car and
the battery covers the house.

Safety:
  * below min SOC                -> pause the battery (Passive 0 W)
  * car sensor unavailable       -> return to Auto (feature can't function)
  * grid sensor unavailable      -> pause (Passive 0 W) so nothing feeds the car
  * device unreachable           -> Passive cd_time expires, battery auto-reverts
Device writes are throttled (deadband + minimum interval) so we never spam the
UDP link, and the Passive setpoint is refreshed before its countdown expires.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .api import MarstekClient, MarstekError
from .const import (
    CAR_EXCL_CD_TIME_S,
    CAR_EXCL_CONTROLLING,
    CAR_EXCL_DEADBAND_W,
    CAR_EXCL_DISABLED,
    CAR_EXCL_FAILSAFE,
    CAR_EXCL_GAIN,
    CAR_EXCL_IDLE,
    CAR_EXCL_MIN_WRITE_INTERVAL_S,
    CAR_EXCL_OFF_FACTOR,
    CAR_EXCL_REAPPLY_S,
    CONF_CAR_POWER_ENTITY,
    CONF_CAR_THRESHOLD_W,
    CONF_GRID_POWER_ENTITY,
    CONF_MANAGER_MAX_DISCHARGE_W,
    CONF_MANAGER_MIN_SOC,
    CONF_MANAGER_STALE_TIMEOUT_S,
    DEFAULT_CAR_THRESHOLD_W,
    DEFAULT_MANAGER_MAX_DISCHARGE_W,
    DEFAULT_MANAGER_MIN_SOC,
    DEFAULT_MANAGER_STALE_TIMEOUT_S,
    Mode,
)
from .coordinator import MarstekCoordinator

_LOGGER = logging.getLogger(__name__)


class CarExclusionController:
    """Keeps the battery from discharging into the car while charging."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        entry: ConfigEntry,
        coordinator: MarstekCoordinator,
        client: MarstekClient,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.client = client

        self._enabled = False
        self._state = CAR_EXCL_DISABLED
        self._setpoint_w = 0.0  # current commanded discharge (device: + = discharge)
        self._last_write_at: datetime | None = None
        self._unsub_coord: Any = None
        self._unsub_car: Any = None

    @property
    def state(self) -> str:
        return self._state

    # -- lifecycle --

    async def async_start(self) -> None:
        self._unsub_coord = self.coordinator.async_add_listener(self._on_coordinator_update)

    async def async_stop(self) -> None:
        if self._unsub_coord is not None:
            self._unsub_coord()
            self._unsub_coord = None
        self._unsubscribe_car()
        self._enabled = False
        self._state = CAR_EXCL_DISABLED
        self.coordinator.car_exclusion_active = False

    async def async_set_enabled(self, enabled: bool) -> None:
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if enabled:
            self._subscribe_car()
            self._state = CAR_EXCL_IDLE
            await self._evaluate()
        else:
            self._unsubscribe_car()
            await self._release("controller disabled")
            self._state = CAR_EXCL_DISABLED

    # -- hooks --

    @callback
    def _on_coordinator_update(self) -> None:
        if self._enabled:
            self.hass.async_create_task(self._evaluate())

    @callback
    def _on_car_state_change(self, event: Event[EventStateChangedData]) -> None:
        if self._enabled:
            self.hass.async_create_task(self._evaluate())

    def _subscribe_car(self) -> None:
        entity_id = self.entry.options.get(CONF_CAR_POWER_ENTITY)
        if not entity_id or self._unsub_car is not None:
            return
        self._unsub_car = async_track_state_change_event(
            self.hass, [entity_id], self._on_car_state_change
        )

    def _unsubscribe_car(self) -> None:
        if self._unsub_car is not None:
            self._unsub_car()
            self._unsub_car = None

    # -- core loop --

    async def _evaluate(self) -> None:
        if not self._enabled:
            return
        opts = self._opts()
        snap = self.coordinator.data

        # Device unreachable / stale -> can't command; cd_time will auto-revert.
        if snap is None or snap.last_seen is None or (
            (dt_util.utcnow() - snap.last_seen).total_seconds() > opts["stale_s"]
        ):
            self._state = CAR_EXCL_FAILSAFE
            self.coordinator.car_exclusion_active = False
            _LOGGER.warning("Car-exclusion: device data stale; relying on Passive cd_time revert")
            return

        car = self._read_number(opts["car_entity"])
        # Car sensor missing -> we can't tell if the car is charging; hand back to Auto.
        if car is None:
            await self._release("car sensor unavailable")
            self._state = CAR_EXCL_FAILSAFE
            return

        # Hysteresis: engage above threshold, disengage below threshold * factor.
        on_threshold = opts["threshold"]
        off_threshold = on_threshold * CAR_EXCL_OFF_FACTOR
        charging = car >= on_threshold if not self.coordinator.car_exclusion_active else car >= off_threshold

        if not charging:
            await self._release("car idle")
            self._state = CAR_EXCL_IDLE
            return

        # Car is charging -> we take over.
        # Floor: never discharge below min SOC; just pause the battery.
        if snap.soc_pct is not None and snap.soc_pct <= opts["min_soc"]:
            await self._command(0.0, snap, reason=f"SOC {snap.soc_pct} <= min")
            self._state = CAR_EXCL_CONTROLLING
            return

        grid = self._read_number(opts["grid_entity"]) if opts["grid_entity"] else None
        if grid is None:
            # Can't run the feedback without the grid reading. Pause the battery so
            # it doesn't feed the car (honours the primary goal).
            await self._command(0.0, snap, reason="grid sensor unavailable; pausing")
            self._state = CAR_EXCL_FAILSAFE
            return

        # Feedback. Seed the setpoint the first time we engage from the battery's
        # current discharge minus the car, so we land near target immediately.
        if not self.coordinator.car_exclusion_active:
            self._setpoint_w = max(0.0, (snap.discharge_power_w or 0.0) - car)

        error = grid - car
        desired = self._setpoint_w + CAR_EXCL_GAIN * error
        desired = min(max(desired, 0.0), float(opts["max_discharge"]))
        await self._command(desired, snap, reason=f"grid={grid:.0f} car={car:.0f} err={error:.0f}")
        self._state = CAR_EXCL_CONTROLLING

    async def _command(self, discharge_w: float, snap: Any, *, reason: str) -> None:
        """Throttled Passive write. Device convention: positive power = discharge."""
        now = dt_util.utcnow()
        engaging = not self.coordinator.car_exclusion_active
        changed = abs(discharge_w - self._setpoint_w) >= CAR_EXCL_DEADBAND_W
        due_refresh = (
            self._last_write_at is None
            or (now - self._last_write_at).total_seconds() >= CAR_EXCL_REAPPLY_S
        )
        min_interval_ok = (
            self._last_write_at is None
            or (now - self._last_write_at).total_seconds() >= CAR_EXCL_MIN_WRITE_INTERVAL_S
        )

        if not engaging and not due_refresh and not (changed and min_interval_ok):
            # Within deadband and refresh not due yet — leave the setpoint alone.
            self._setpoint_w = discharge_w
            return

        ok = await self._safe_set_passive(int(round(discharge_w)), reason=reason)
        if ok:
            self._setpoint_w = discharge_w
            self._last_write_at = now
            self.coordinator.car_exclusion_active = True

    async def _release(self, reason: str) -> None:
        """Hand control back to native Auto (only if we were controlling)."""
        if not self.coordinator.car_exclusion_active:
            return
        try:
            await self.client.es_set_mode(Mode.AUTO, {"enable": 1})
            _LOGGER.info("Car-exclusion: returned to Auto (%s)", reason)
        except MarstekError as exc:  # pragma: no cover - device may be offline
            _LOGGER.warning("Car-exclusion: failed to return to Auto (%s): %s", reason, exc)
        self.coordinator.car_exclusion_active = False
        self._setpoint_w = 0.0
        self._last_write_at = None

    async def _safe_set_passive(self, discharge_w: int, *, reason: str) -> bool:
        try:
            await self.client.es_set_mode(
                Mode.PASSIVE, {"power": discharge_w, "cd_time": CAR_EXCL_CD_TIME_S}
            )
        except MarstekError as exc:
            _LOGGER.warning("Car-exclusion: Passive write failed (%s): %s", reason, exc)
            return False
        _LOGGER.debug("Car-exclusion: Passive discharge=%sW (%s)", discharge_w, reason)
        return True

    # -- helpers --

    def _read_number(self, entity_id: str | None) -> float | None:
        if not entity_id:
            return None
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (None, "", "unknown", "unavailable"):
            return None
        try:
            return float(state.state)
        except (TypeError, ValueError):
            return None

    def _opts(self) -> dict[str, Any]:
        o = self.entry.options
        return {
            "car_entity": o.get(CONF_CAR_POWER_ENTITY),
            "grid_entity": o.get(CONF_GRID_POWER_ENTITY),
            "threshold": float(o.get(CONF_CAR_THRESHOLD_W, DEFAULT_CAR_THRESHOLD_W)),
            "min_soc": int(o.get(CONF_MANAGER_MIN_SOC, DEFAULT_MANAGER_MIN_SOC)),
            "max_discharge": int(
                o.get(CONF_MANAGER_MAX_DISCHARGE_W, DEFAULT_MANAGER_MAX_DISCHARGE_W)
            ),
            "stale_s": int(o.get(CONF_MANAGER_STALE_TIMEOUT_S, DEFAULT_MANAGER_STALE_TIMEOUT_S)),
        }
