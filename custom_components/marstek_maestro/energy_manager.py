"""Forecast-driven energy manager (v2).

Opt-in via the `manager_enable` switch. While enabled, the manager:

  1. Re-evaluates on every coordinator update AND on every state change of the
     configured solar-forecast entity.
  2. Maintains a safety envelope: stale data, missing forecast, SOC bounds,
     and power caps all cause a fail-safe back to Auto mode.
  3. Schedules grid-charge windows via Passive mode when the next-day forecast
     predicts a deficit relative to usable battery capacity.
  4. Otherwise sets Auto and lets the battery's native self-consumption run.
  5. Applies deadband + minimum dwell time to prevent oscillation.
  6. While in an active Passive window, re-applies the setpoint before the
     device's cd_time expires (protocol §4.9).

Scope (Q002): predictive solar-forecast charging only. Time-of-use and
peak-shaving are explicitly out of scope.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .api import MarstekClient, MarstekError
from .const import (
    CONF_MANAGER_DEADBAND_KWH,
    CONF_MANAGER_MAX_CHARGE_W,
    CONF_MANAGER_MAX_DISCHARGE_W,
    CONF_MANAGER_MAX_SOC,
    CONF_MANAGER_MIN_DWELL_S,
    CONF_MANAGER_MIN_SOC,
    CONF_MANAGER_STALE_TIMEOUT_S,
    CONF_PV_FORECAST_ENTITY,
    DEFAULT_MANAGER_DEADBAND_KWH,
    DEFAULT_MANAGER_MAX_CHARGE_W,
    DEFAULT_MANAGER_MAX_DISCHARGE_W,
    DEFAULT_MANAGER_MAX_SOC,
    DEFAULT_MANAGER_MIN_DWELL_S,
    DEFAULT_MANAGER_MIN_SOC,
    DEFAULT_MANAGER_STALE_TIMEOUT_S,
    MANAGER_STATE_CHARGING,
    MANAGER_STATE_DISABLED,
    MANAGER_STATE_DISCHARGING,
    MANAGER_STATE_FAILSAFE,
    MANAGER_STATE_IDLE,
    Mode,
)
from .coordinator import MarstekCoordinator, MarstekSnapshot

_LOGGER = logging.getLogger(__name__)

# How often to re-apply the Passive setpoint while a window is active. We pick
# half of cd_time so the next re-apply lands well before expiry (protocol §4.9).
_REAPPLY_FRACTION = 0.5
# Hard cap: never sleep longer than this between re-applies.
_REAPPLY_MAX_S = 60


@dataclass(slots=True)
class _Decision:
    """The output of one evaluate() call."""

    mode: Mode
    passive_power_w: int = 0
    passive_duration_s: int = 0
    reason: str = ""


class MarstekEnergyManager:
    """Owns the manager_enable state, the forecast subscription, and the decision loop."""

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
        self._state = MANAGER_STATE_DISABLED
        self._last_decision: _Decision | None = None
        self._last_decision_at: datetime | None = None
        self._last_applied_at: datetime | None = None
        self._unsub_coord: Any = None
        self._unsub_forecast: Any = None
        # Most-recent forecast value (kWh remaining over the horizon the entity exposes).
        self._forecast_kwh: float | None = None
        self._forecast_at: datetime | None = None

    # -- public --

    @property
    def state(self) -> str:
        return self._state

    async def async_start(self) -> None:
        """Wire the coordinator listener immediately; enable disabled by default."""
        self._unsub_coord = self.coordinator.async_add_listener(self._on_coordinator_update)

    async def async_stop(self) -> None:
        """Tear down all subscriptions. Called from async_unload_entry."""
        if self._unsub_coord is not None:
            self._unsub_coord()
            self._unsub_coord = None
        self._unsubscribe_forecast()
        self._enabled = False
        self._state = MANAGER_STATE_DISABLED

    async def async_set_enabled(self, enabled: bool) -> None:
        """Flip manager on/off. Off-transition hands control back to Auto."""
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if enabled:
            self._subscribe_forecast()
            self._state = MANAGER_STATE_IDLE
            await self._evaluate()
        else:
            self._unsubscribe_forecast()
            self._state = MANAGER_STATE_DISABLED
            await self._safe_set_mode(Mode.AUTO, {"enable": 1}, reason="manager disabled")

    # -- coordinator + forecast hooks --

    @callback
    def _on_coordinator_update(self) -> None:
        if not self._enabled:
            return
        # Schedule, don't block the coordinator's callback.
        self.hass.async_create_task(self._evaluate())

    def _subscribe_forecast(self) -> None:
        entity_id = self._forecast_entity_id()
        if not entity_id or self._unsub_forecast is not None:
            return
        self._unsub_forecast = async_track_state_change_event(
            self.hass, [entity_id], self._on_forecast_state_change
        )

    def _unsubscribe_forecast(self) -> None:
        if self._unsub_forecast is not None:
            self._unsub_forecast()
            self._unsub_forecast = None

    @callback
    def _on_forecast_state_change(self, event: Event[EventStateChangedData]) -> None:
        if not self._enabled:
            return
        new = event.data.get("new_state")
        if new is None:
            return
        try:
            self._forecast_kwh = float(new.state)
            self._forecast_at = dt_util.utcnow()
        except (TypeError, ValueError):
            self._forecast_kwh = None
            self._forecast_at = None
        self.hass.async_create_task(self._evaluate())

    def _forecast_entity_id(self) -> str | None:
        value = self.entry.options.get(CONF_PV_FORECAST_ENTITY)
        return value if value else None

    # -- evaluate / decide --

    async def _evaluate(self) -> None:
        """One pass of the decision loop."""
        snapshot = self.coordinator.data
        opts = self._opts()

        # Yield to the car-exclusion controller — if it's actively holding a
        # Passive setpoint, we must not fight it over the mode.
        if getattr(self.coordinator, "car_exclusion_active", False):
            return

        if snapshot is None:
            await self._failsafe("no snapshot yet")
            return

        # Stale data?
        if snapshot.last_seen is None or (
            dt_util.utcnow() - snapshot.last_seen
            > timedelta(seconds=opts.stale_timeout_s)
        ):
            await self._failsafe("device data stale")
            return

        # Forecast required if entity configured.
        forecast_entity = self._forecast_entity_id()
        if forecast_entity:
            self._refresh_forecast_from_state(forecast_entity)
            if self._forecast_kwh is None or (
                self._forecast_at is None
                or dt_util.utcnow() - self._forecast_at
                > timedelta(seconds=opts.stale_timeout_s)
            ):
                await self._failsafe("forecast unavailable or stale")
                return

        decision = self._decide(snapshot, opts)
        await self._apply(decision, opts)

    def _refresh_forecast_from_state(self, entity_id: str) -> None:
        """Pick up the forecast even if we haven't received a state-change event yet."""
        state = self.hass.states.get(entity_id)
        if state is None:
            return
        try:
            self._forecast_kwh = float(state.state)
            self._forecast_at = dt_util.utcnow()
        except (TypeError, ValueError):
            return

    def _decide(self, snapshot: MarstekSnapshot, opts: _Options) -> _Decision:
        """Decide what mode + setpoint we want, given snapshot + forecast."""
        # No forecast configured → behave like a passthrough to Auto (manager-enable still
        # gates writes, so this matters only as the "what should I write right now" decision).
        if self._forecast_kwh is None or snapshot.bat_rated_kwh is None or snapshot.soc_pct is None:
            return _Decision(Mode.AUTO, reason="no forecast / capacity / soc")

        usable_kwh = (opts.max_soc - opts.min_soc) / 100.0 * snapshot.bat_rated_kwh
        current_kwh = snapshot.soc_pct / 100.0 * snapshot.bat_rated_kwh
        # Coarse strategy: if forecasted PV over the horizon won't cover usable shortfall,
        # schedule a grid-charge window.
        target_kwh = opts.min_soc / 100.0 * snapshot.bat_rated_kwh + max(
            usable_kwh - self._forecast_kwh, 0.0
        )
        shortfall_kwh = target_kwh - current_kwh

        if shortfall_kwh > opts.deadband_kwh:
            charge_w = int(opts.max_charge_w)
            return _Decision(
                Mode.PASSIVE,
                passive_power_w=-charge_w,  # negative = charge, per docs/protocol.md §3
                passive_duration_s=300,
                reason=f"shortfall {shortfall_kwh:.2f} kWh > deadband",
            )

        if shortfall_kwh < -opts.deadband_kwh:
            # We have plenty — leave it to native Auto self-consumption.
            return _Decision(Mode.AUTO, reason=f"surplus {-shortfall_kwh:.2f} kWh; Auto")

        return _Decision(Mode.AUTO, reason="within deadband; Auto")

    async def _apply(self, decision: _Decision, opts: _Options) -> None:
        """Apply a decision, honouring deadband + min-dwell + power caps."""
        now = dt_util.utcnow()
        snapshot = self.coordinator.data

        # SOC envelope checks
        if snapshot and snapshot.soc_pct is not None:
            if decision.mode == Mode.PASSIVE and decision.passive_power_w < 0:
                # charging
                if snapshot.soc_pct >= opts.max_soc:
                    decision = _Decision(Mode.AUTO, reason=f"SOC {snapshot.soc_pct} ≥ max")
            if decision.mode == Mode.PASSIVE and decision.passive_power_w > 0:
                # discharging
                if snapshot.soc_pct <= opts.min_soc:
                    decision = _Decision(Mode.AUTO, reason=f"SOC {snapshot.soc_pct} ≤ min")

        # Clip power to caps
        if decision.mode == Mode.PASSIVE:
            if decision.passive_power_w < -opts.max_charge_w:
                decision.passive_power_w = -opts.max_charge_w
            elif decision.passive_power_w > opts.max_discharge_w:
                decision.passive_power_w = opts.max_discharge_w

        # Min-dwell: same decision must hold for at least dwell seconds before changing.
        if (
            self._last_decision is not None
            and self._last_decision_at is not None
            and decision.mode != self._last_decision.mode
            and (now - self._last_decision_at) < timedelta(seconds=opts.min_dwell_s)
        ):
            _LOGGER.debug(
                "Manager: holding %s (min-dwell %ss not elapsed)",
                self._last_decision.mode.value,
                opts.min_dwell_s,
            )
            return

        # No-op if identical to last applied decision — EXCEPT for Passive, where the
        # device's cd_time expires and we must re-apply before that happens (§4.9).
        if (
            self._last_decision is not None
            and decision.mode == self._last_decision.mode
            and decision.passive_power_w == self._last_decision.passive_power_w
            and decision.passive_duration_s == self._last_decision.passive_duration_s
        ):
            if decision.mode != Mode.PASSIVE:
                return
            # Re-apply if more than min(cd_time/2, 60s) has passed since the last apply.
            if self._last_applied_at is None:
                pass  # fall through, apply
            else:
                reapply_after_s = min(
                    decision.passive_duration_s * _REAPPLY_FRACTION, _REAPPLY_MAX_S
                )
                if (now - self._last_applied_at).total_seconds() < reapply_after_s:
                    return

        # Apply.
        if decision.mode == Mode.PASSIVE:
            ok = await self._safe_set_mode(
                Mode.PASSIVE,
                {"power": decision.passive_power_w, "cd_time": decision.passive_duration_s},
                reason=decision.reason,
            )
            if ok:
                self._state = (
                    MANAGER_STATE_CHARGING if decision.passive_power_w < 0 else MANAGER_STATE_DISCHARGING
                )
        else:
            ok = await self._safe_set_mode(Mode.AUTO, {"enable": 1}, reason=decision.reason)
            if ok:
                self._state = MANAGER_STATE_IDLE

        if ok:
            if self._last_decision is None or decision.mode != self._last_decision.mode:
                self._last_decision_at = now
            self._last_decision = decision
            self._last_applied_at = now

    async def _safe_set_mode(self, mode: Mode, cfg: dict[str, Any], *, reason: str) -> bool:
        """Single chokepoint for device writes. Logs + swallows transport errors."""
        try:
            await self.client.es_set_mode(mode, cfg)
        except MarstekError as exc:
            _LOGGER.warning("Manager: failed to set %s (%s): %s", mode.value, reason, exc)
            return False
        _LOGGER.info("Manager: set %s (%s)", mode.value, reason)
        return True

    async def _failsafe(self, reason: str) -> None:
        """Fall back to Auto, mark state as failsafe."""
        if self._state == MANAGER_STATE_FAILSAFE:
            return  # already in failsafe, don't spam writes
        _LOGGER.warning("Manager failsafe: %s", reason)
        await self._safe_set_mode(Mode.AUTO, {"enable": 1}, reason=f"failsafe: {reason}")
        self._state = MANAGER_STATE_FAILSAFE
        self._last_decision = None
        self._last_decision_at = None
        self._last_applied_at = None

    # -- options snapshot --

    def _opts(self) -> _Options:
        o = self.entry.options
        return _Options(
            min_soc=int(o.get(CONF_MANAGER_MIN_SOC, DEFAULT_MANAGER_MIN_SOC)),
            max_soc=int(o.get(CONF_MANAGER_MAX_SOC, DEFAULT_MANAGER_MAX_SOC)),
            max_charge_w=int(o.get(CONF_MANAGER_MAX_CHARGE_W, DEFAULT_MANAGER_MAX_CHARGE_W)),
            max_discharge_w=int(
                o.get(CONF_MANAGER_MAX_DISCHARGE_W, DEFAULT_MANAGER_MAX_DISCHARGE_W)
            ),
            stale_timeout_s=int(
                o.get(CONF_MANAGER_STALE_TIMEOUT_S, DEFAULT_MANAGER_STALE_TIMEOUT_S)
            ),
            deadband_kwh=float(o.get(CONF_MANAGER_DEADBAND_KWH, DEFAULT_MANAGER_DEADBAND_KWH)),
            min_dwell_s=int(o.get(CONF_MANAGER_MIN_DWELL_S, DEFAULT_MANAGER_MIN_DWELL_S)),
        )


@dataclass(slots=True)
class _Options:
    min_soc: int
    max_soc: int
    max_charge_w: int
    max_discharge_w: int
    stale_timeout_s: int
    deadband_kwh: float
    min_dwell_s: int
