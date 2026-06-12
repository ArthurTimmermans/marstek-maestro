"""DataUpdateCoordinator for the Marstek Maestro integration.

Responsibilities:
  - Tiered polling (Q008): fast tier every tick, slow tier every Nth tick.
  - Normalise raw protocol responses into a single MarstekSnapshot.
  - Wh-vs-kWh quirk detection + application (Q006).
  - Apply spec scaling (input/output_energy × 0.1 — protocol §4.3).
  - Riemann integration of battery power into charge/discharge kWh
    accumulators (Q013) with gap-safe behaviour.
  - Firmware-floor gate (Q005) — refuse to keep operating on <v148.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import MarstekApiError, MarstekClient, MarstekError
from .const import (
    CONF_CURRENCY,
    CONF_ENERGY_UNIT_QUIRK,
    CONF_POLL_INTERVAL_S,
    DEFAULT_BATTERY_COST,
    DEFAULT_CURRENCY,
    DEFAULT_ENERGY_UNIT_QUIRK,
    DEFAULT_EXPORT_PRICE,
    DEFAULT_IMPORT_PRICE,
    DOMAIN,
    MIN_FIRMWARE_VERSION,
    MIN_POLL_INTERVAL_S,
    POLL_BASE_S,
    POLL_SLOW_RATIO,
    WH_QUIRK_THRESHOLD,
    Mode,
)

_LOGGER = logging.getLogger(__name__)

# Defensive map for the case where firmware returns `mode` as an int
# instead of a string. Pin the exact mapping once observed on hardware.
_NUMERIC_MODE_MAP: dict[int, Mode] = {
    0: Mode.AUTO,
    1: Mode.AI,
    2: Mode.MANUAL,
    3: Mode.PASSIVE,
    4: Mode.UPS,
}

# Treat any gap longer than this as a discontinuity and skip integration.
# An HA outage or laptop sleep should not generate huge spurious energy.
_MAX_INTEGRATION_GAP = timedelta(hours=1)


@dataclass(slots=True)
class MarstekSnapshot:
    """Canonical, post-normalisation device state. Entities consume this."""

    # device
    device: str = ""
    firmware: int = 0
    ip: str = ""
    wifi_mac: str = ""
    ble_mac: str = ""
    wifi_name: str | None = None

    # battery
    soc_pct: float | None = None
    bat_temp_c: float | None = None
    bat_remaining_kwh: float | None = None
    bat_rated_kwh: float | None = None
    charg_flag: bool | None = None
    dischrg_flag: bool | None = None

    # power
    battery_power_w: float | None = None
    charge_power_w: float = 0.0
    discharge_power_w: float = 0.0
    ongrid_power_w: float | None = None
    offgrid_power_w: float | None = None
    pv_power_w: float | None = None
    # "device" if bat_power came straight from ES.GetStatus, "derived" if we
    # computed it from the AC power balance (firmware that omits bat_power).
    battery_power_source: str = "unknown"

    # cumulative energy (kWh)
    charge_energy_kwh: float = 0.0
    discharge_energy_kwh: float = 0.0
    total_pv_energy_kwh: float | None = None
    total_grid_input_energy_kwh: float | None = None
    total_grid_output_energy_kwh: float | None = None
    total_load_energy_kwh: float | None = None
    ct_input_energy_kwh: float | None = None
    ct_output_energy_kwh: float | None = None

    # mode / CT
    mode: Mode | None = None
    ct_state: int | None = None
    a_power_w: float | None = None
    b_power_w: float | None = None
    c_power_w: float | None = None
    ct_total_power_w: float | None = None

    # diagnostics
    rssi: int | None = None
    ssid: str | None = None
    ble_state: str | None = None
    last_seen: datetime | None = None

    # --- Modbus-specific fields (None on the UDP transport) ---
    battery_voltage_v: float | None = None
    battery_current_a: float | None = None
    ac_power_w: float | None = None
    ac_voltage_v: float | None = None
    ac_frequency_hz: float | None = None
    cycle_count: int | None = None
    inverter_state: int | None = None
    work_mode: str | None = None  # manual / anti_feed / trade_mode
    force_mode: str | None = None  # standby / charge / discharge
    set_charge_power_w: float | None = None
    set_discharge_power_w: float | None = None
    max_charge_power_w: float | None = None
    max_discharge_power_w: float | None = None
    rs485_control_on: bool | None = None

    # quirk state (exposed so the diagnostics sensor / debug logs can see it)
    energy_unit_quirk_active: bool = False

    # raw caches for tests / debugging
    raw: dict[str, Any] = field(default_factory=dict)


class MarstekCoordinator(DataUpdateCoordinator[MarstekSnapshot]):
    """Coordinator that polls the device and exposes a normalised snapshot."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        entry: ConfigEntry,
        client: MarstekClient,
    ) -> None:
        poll_s = int(entry.options.get(CONF_POLL_INTERVAL_S, POLL_BASE_S))
        poll_s = max(poll_s, MIN_POLL_INTERVAL_S)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}:{entry.entry_id[:6]}",
            update_interval=timedelta(seconds=poll_s),
        )
        self.entry = entry
        self.client = client

        self._tick = 0
        self._last_integration_at: datetime | None = None
        self._charge_kwh = 0.0
        self._discharge_kwh = 0.0
        # filled in on first refresh
        self._device_meta: dict[str, Any] = {}
        self._quirk_setting = str(
            entry.options.get(CONF_ENERGY_UNIT_QUIRK, DEFAULT_ENERGY_UNIT_QUIRK)
        ).lower()
        self._quirk_active = False
        self._quirk_decided = False

        # --- Economics (prices/cost overridden by number entities on load) ---
        self.currency = str(entry.options.get(CONF_CURRENCY, DEFAULT_CURRENCY))
        self._import_price = DEFAULT_IMPORT_PRICE
        self._export_price = DEFAULT_EXPORT_PRICE
        self.battery_cost = DEFAULT_BATTERY_COST
        self._savings_eur = 0.0
        self._savings_started_at: datetime | None = None

    # -- public accumulator API (used by RestoreEntity flow in sensor.py) --

    def restore_charge_energy(self, value: float) -> None:
        """Seed the charge-energy accumulator (called on entity restore)."""
        if value > self._charge_kwh:
            self._charge_kwh = value

    def restore_discharge_energy(self, value: float) -> None:
        """Seed the discharge-energy accumulator (called on entity restore)."""
        if value > self._discharge_kwh:
            self._discharge_kwh = value

    # -- economics: prices/cost are pushed in by the number entities ----------

    def set_import_price(self, value: float) -> None:
        self._import_price = max(0.0, float(value))

    def set_export_price(self, value: float) -> None:
        self._export_price = max(0.0, float(value))

    def set_battery_cost(self, value: float) -> None:
        self.battery_cost = max(0.0, float(value))

    def restore_savings(self, value: float, started_at: datetime | None) -> None:
        """Seed the savings accumulator + start time (called on entity restore)."""
        if value > self._savings_eur:
            self._savings_eur = value
        if started_at is not None and self._savings_started_at is None:
            self._savings_started_at = started_at

    @property
    def import_price(self) -> float:
        return self._import_price

    @property
    def export_price(self) -> float:
        return self._export_price

    @property
    def savings_eur(self) -> float:
        return self._savings_eur

    @property
    def savings_started_at(self) -> datetime | None:
        return self._savings_started_at

    # -- main update -------------------------------------------------------

    async def _async_update_data(self) -> MarstekSnapshot:
        """Fetch one round of data and return a normalised snapshot."""
        try:
            if self._tick == 0:
                # First poll: device metadata + firmware-floor gate.
                self._device_meta = await self.client.get_device()
                firmware = int(self._device_meta.get("ver", 0))
                if firmware < MIN_FIRMWARE_VERSION:
                    raise ConfigEntryError(
                        f"Firmware v{firmware} is below the minimum supported "
                        f"v{MIN_FIRMWARE_VERSION}. Update via the Marstek app."
                    )

            bat = await self.client.bat_get_status()
            es_status = await self.client.es_get_status()
            es_mode = await self.client.es_get_mode()

            if self._tick % POLL_SLOW_RATIO == 0:
                wifi = await self.client.wifi_get_status()
                ble = await self.client.ble_get_status()
            else:
                wifi = ble = None

        except MarstekApiError as exc:
            raise UpdateFailed(f"Device error: {exc}") from exc
        except MarstekError as exc:
            raise UpdateFailed(f"Transport error: {exc}") from exc

        self._tick += 1

        snapshot = self._normalise(bat, es_status, es_mode, wifi, ble)
        self._integrate_energy(snapshot)
        return snapshot

    # -- normalisation -----------------------------------------------------

    def _normalise(
        self,
        bat: dict[str, Any],
        es_status: dict[str, Any],
        es_mode: dict[str, Any],
        wifi: dict[str, Any] | None,
        ble: dict[str, Any] | None,
    ) -> MarstekSnapshot:
        """Convert raw API responses into a MarstekSnapshot."""
        meta = self._device_meta
        snap = MarstekSnapshot(
            device=str(meta.get("device", "")),
            firmware=int(meta.get("ver", 0)),
            ip=str(meta.get("ip", "")),
            wifi_mac=str(meta.get("wifi_mac", "")),
            ble_mac=str(meta.get("ble_mac", "")),
            wifi_name=meta.get("wifi_name"),
            last_seen=dt_util.utcnow(),
        )

        snap.raw = {"bat": bat, "es_status": es_status, "es_mode": es_mode, "wifi": wifi, "ble": ble}

        # --- Wh-quirk decision (one-shot, on first observed rated_capacity)
        rated_raw = _as_float(bat.get("rated_capacity"))
        if not self._quirk_decided and rated_raw is not None:
            self._decide_quirk(rated_raw)

        wh_mul = 1000.0 if self._quirk_active else 1.0
        snap.energy_unit_quirk_active = self._quirk_active

        # --- Battery ---
        snap.soc_pct = _as_float(bat.get("soc"))
        snap.bat_temp_c = _as_float(bat.get("bat_temp"))
        bat_remaining = _as_float(bat.get("bat_capacity"))
        bat_rated = _as_float(bat.get("rated_capacity"))
        snap.bat_remaining_kwh = (
            bat_remaining * wh_mul / 1000.0 if bat_remaining is not None else None
        )
        snap.bat_rated_kwh = bat_rated * wh_mul / 1000.0 if bat_rated is not None else None
        snap.charg_flag = bool(bat.get("charg_flag")) if "charg_flag" in bat else None
        snap.dischrg_flag = bool(bat.get("dischrg_flag")) if "dischrg_flag" in bat else None

        # --- ES.GetStatus power + cumulative energy ---
        snap.pv_power_w = _as_float(es_status.get("pv_power"))
        snap.ongrid_power_w = _as_float(es_status.get("ongrid_power"))
        snap.offgrid_power_w = _as_float(es_status.get("offgrid_power"))

        # Battery power. The spec promises `bat_power`, but some firmware
        # (e.g. "VenusE 3.0") OMITS it entirely. When it's missing, derive it
        # from the inverter's AC power balance:
        #
        #     charge(+) = pv_power - ongrid_power - offgrid_power
        #
        # Rationale (no local DC source other than PV): everything the inverter
        # pushes to the grid (ongrid) or a local UPS load (offgrid) that isn't
        # coming from PV must come out of the battery, and vice-versa. With the
        # observed sign convention, ongrid_power > 0 means exporting (battery
        # discharging), so a discharging battery yields a negative battery_power
        # — matching our "+ = charge" convention (protocol.md §3).
        raw_bat_power = _as_float(es_status.get("bat_power"))
        if raw_bat_power is not None:
            snap.battery_power_w = raw_bat_power
            snap.battery_power_source = "device"
        elif "ongrid_power" in es_status:
            pv = snap.pv_power_w or 0.0
            ongrid = snap.ongrid_power_w or 0.0
            offgrid = snap.offgrid_power_w or 0.0
            snap.battery_power_w = pv - ongrid - offgrid
            snap.battery_power_source = "derived"
        else:
            snap.battery_power_w = None
            snap.battery_power_source = "unknown"

        if snap.battery_power_w is not None:
            snap.charge_power_w = max(snap.battery_power_w, 0.0)
            snap.discharge_power_w = max(-snap.battery_power_w, 0.0)

        total_pv = _as_float(es_status.get("total_pv_energy"))
        total_grid_in = _as_float(es_status.get("total_grid_input_energy"))
        total_grid_out = _as_float(es_status.get("total_grid_output_energy"))
        total_load = _as_float(es_status.get("total_load_energy"))
        snap.total_pv_energy_kwh = total_pv * wh_mul / 1000.0 if total_pv is not None else None
        snap.total_grid_input_energy_kwh = (
            total_grid_in * wh_mul / 1000.0 if total_grid_in is not None else None
        )
        snap.total_grid_output_energy_kwh = (
            total_grid_out * wh_mul / 1000.0 if total_grid_out is not None else None
        )
        snap.total_load_energy_kwh = total_load * wh_mul / 1000.0 if total_load is not None else None

        # --- ES.GetMode ---
        snap.mode = _coerce_mode(es_mode.get("mode"))
        snap.ct_state = _as_int(es_mode.get("ct_state"))
        snap.a_power_w = _as_float(es_mode.get("a_power"))
        snap.b_power_w = _as_float(es_mode.get("b_power"))
        snap.c_power_w = _as_float(es_mode.get("c_power"))
        snap.ct_total_power_w = _as_float(es_mode.get("total_power"))

        # ES.GetMode's input/output_energy: spec scaling ×0.1 (protocol §4.3),
        # then Wh-quirk multiplier, then Wh → kWh.
        ct_in_raw = _as_float(es_mode.get("input_energy"))
        ct_out_raw = _as_float(es_mode.get("output_energy"))
        if ct_in_raw is not None:
            snap.ct_input_energy_kwh = ct_in_raw * 0.1 * wh_mul / 1000.0
        if ct_out_raw is not None:
            snap.ct_output_energy_kwh = ct_out_raw * 0.1 * wh_mul / 1000.0

        # --- Slow tier (diagnostics) ---
        if wifi is not None:
            snap.rssi = _as_int(wifi.get("rssi"))
            snap.ssid = wifi.get("ssid")
        if ble is not None:
            snap.ble_state = ble.get("state")

        return snap

    # -- helpers -----------------------------------------------------------

    def _decide_quirk(self, rated_raw: float) -> None:
        """Decide the Wh-quirk state once based on the first observed rated_capacity."""
        match self._quirk_setting:
            case "wh":
                active = False
            case "kwh":
                active = True
            case _:  # "auto" or anything else
                active = rated_raw < WH_QUIRK_THRESHOLD
        self._quirk_active = active
        self._quirk_decided = True
        _LOGGER.info(
            "Energy-unit quirk decided: active=%s (setting=%s, first rated_capacity=%s)",
            active,
            self._quirk_setting,
            rated_raw,
        )

    def _integrate_energy(self, snapshot: MarstekSnapshot) -> None:
        """Riemann-integrate battery power into charge/discharge kWh accumulators."""
        now = snapshot.last_seen
        if now is None or snapshot.battery_power_w is None:
            return
        last = self._last_integration_at
        self._last_integration_at = now
        if last is None:
            return  # First sample defines the start of the next interval; no work to do.
        gap = now - last
        if gap <= timedelta(0) or gap > _MAX_INTEGRATION_GAP:
            _LOGGER.debug("Skipping integration: gap=%s (out of bounds)", gap)
            return
        dt_h = gap.total_seconds() / 3600.0
        delta_charge_kwh = snapshot.charge_power_w * dt_h / 1000.0
        delta_discharge_kwh = snapshot.discharge_power_w * dt_h / 1000.0
        self._charge_kwh += delta_charge_kwh
        self._discharge_kwh += delta_discharge_kwh
        snapshot.charge_energy_kwh = self._charge_kwh
        snapshot.discharge_energy_kwh = self._discharge_kwh

        # --- Economics: accumulate money saved on this interval --------------
        # Model (self-consumption battery charged from surplus solar):
        #   each kWh discharged avoids a grid import  -> +delta_discharge * import_price
        #   each kWh charged forgoes a grid export    -> -delta_charge   * export_price
        # Accumulating incrementally with the *current* prices means a later
        # price change only affects future increments, never rewrites history.
        if self._savings_started_at is None:
            self._savings_started_at = last
        self._savings_eur += (
            delta_discharge_kwh * self._import_price - delta_charge_kwh * self._export_price
        )


# --- coercion helpers ---------------------------------------------------------


def _as_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _as_int(value: Any) -> int | None:
    f = _as_float(value)
    return int(f) if f is not None else None


def _coerce_mode(value: Any) -> Mode | None:
    """Spec types `mode` as number but examples use strings. Tolerate both."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return Mode(value)
        except ValueError:
            return None
    if isinstance(value, int):
        return _NUMERIC_MODE_MAP.get(value)
    return None
