"""DataUpdateCoordinator for the Modbus (wired Ethernet) transport.

Builds the same MarstekSnapshot the entities already consume, so the sensor
platform is shared. Differences vs the UDP coordinator:
  - battery power is read directly (register 30001), not derived.
  - charge/discharge energy come from the device's own lifetime counters,
    so they're authoritative (no Riemann integration, no RestoreEntity).
  - savings accumulate from the *delta* of those counters between polls.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CURRENCY,
    CONF_POLL_INTERVAL_S,
    DEFAULT_BATTERY_COST,
    DEFAULT_CURRENCY,
    DEFAULT_EXPORT_PRICE,
    DEFAULT_IMPORT_PRICE,
    DOMAIN,
    FORCE_MODE_FROM_REG,
    RS485_CONTROL_ENABLE,
    WORK_MODE_FROM_REG,
)
from .coordinator import MarstekSnapshot
from .modbus_client import MarstekModbusClient, MarstekModbusError

_LOGGER = logging.getLogger(__name__)

# Modbus is robust, so it tolerates faster polling than the UDP API.
DEFAULT_MODBUS_POLL_S = 15
MIN_MODBUS_POLL_S = 5


class MarstekModbusCoordinator(DataUpdateCoordinator[MarstekSnapshot]):
    """Polls the device over Modbus TCP and exposes a MarstekSnapshot."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        entry: ConfigEntry,
        client: MarstekModbusClient,
    ) -> None:
        poll_s = int(entry.options.get(CONF_POLL_INTERVAL_S, DEFAULT_MODBUS_POLL_S))
        poll_s = max(poll_s, MIN_MODBUS_POLL_S)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}:modbus:{entry.entry_id[:6]}",
            update_interval=timedelta(seconds=poll_s),
        )
        self.entry = entry
        self.client = client

        # --- Economics (mirrors the UDP coordinator's surface; number entities
        #     and sensors call these by name) ---
        self.currency = str(entry.options.get(CONF_CURRENCY, DEFAULT_CURRENCY))
        self._import_price = DEFAULT_IMPORT_PRICE
        self._export_price = DEFAULT_EXPORT_PRICE
        self.battery_cost = DEFAULT_BATTERY_COST
        self._savings_eur = 0.0
        self._savings_started_at: datetime | None = None

        # counter tracking for savings deltas
        self._last_charge_kwh: float | None = None
        self._last_discharge_kwh: float | None = None

    # -- economics API (same names the entities use) --

    def set_import_price(self, value: float) -> None:
        self._import_price = max(0.0, float(value))

    def set_export_price(self, value: float) -> None:
        self._export_price = max(0.0, float(value))

    def set_battery_cost(self, value: float) -> None:
        self.battery_cost = max(0.0, float(value))

    def restore_savings(self, value: float, started_at: datetime | None) -> None:
        if value > self._savings_eur:
            self._savings_eur = value
        if started_at is not None and self._savings_started_at is None:
            self._savings_started_at = started_at

    # Device counters are authoritative on Modbus — restoring derived energy is
    # a no-op, but the methods exist so the shared energy sensors don't break.
    def restore_charge_energy(self, value: float) -> None:  # noqa: D401
        return

    def restore_discharge_energy(self, value: float) -> None:
        return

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

    # -- update --

    async def _async_update_data(self) -> MarstekSnapshot:
        try:
            if not self.client.connected:
                await self.client.connect()
            values = await self.client.read_all()
        except MarstekModbusError as exc:
            raise UpdateFailed(f"Modbus error: {exc}") from exc

        return self._build_snapshot(values)

    def _build_snapshot(self, v: dict[str, Any]) -> MarstekSnapshot:
        snap = MarstekSnapshot(last_seen=dt_util.utcnow())
        snap.raw = {"modbus": v}

        snap.soc_pct = v.get("soc")
        snap.bat_temp_c = v.get("internal_temp")
        snap.bat_rated_kwh = v.get("rated_capacity_kwh")
        if snap.soc_pct is not None and snap.bat_rated_kwh is not None:
            snap.bat_remaining_kwh = snap.soc_pct / 100.0 * snap.bat_rated_kwh

        bp = v.get("battery_power")
        snap.battery_power_w = bp
        if bp is not None:
            snap.charge_power_w = max(bp, 0.0)
            snap.discharge_power_w = max(-bp, 0.0)

        snap.battery_voltage_v = v.get("battery_voltage")
        snap.battery_current_a = v.get("battery_current")
        snap.ac_power_w = v.get("ac_power")
        snap.ongrid_power_w = v.get("ac_power")
        snap.ac_voltage_v = v.get("ac_voltage")
        snap.ac_frequency_hz = v.get("ac_frequency")
        snap.cycle_count = _as_int(v.get("cycle_count"))
        snap.inverter_state = _as_int(v.get("inverter_state"))
        snap.rssi = _as_int(v.get("wifi_rssi"))

        # Device's own lifetime energy counters (authoritative).
        snap.charge_energy_kwh = v.get("total_charge_kwh") or 0.0
        snap.discharge_energy_kwh = v.get("total_discharge_kwh") or 0.0

        # Control state
        wm = _as_int(v.get("user_work_mode"))
        snap.work_mode = WORK_MODE_FROM_REG.get(wm).value if wm in WORK_MODE_FROM_REG else None
        fm = _as_int(v.get("force_mode"))
        snap.force_mode = FORCE_MODE_FROM_REG.get(fm).value if fm in FORCE_MODE_FROM_REG else None
        snap.set_charge_power_w = v.get("set_charge_power")
        snap.set_discharge_power_w = v.get("set_discharge_power")
        snap.max_charge_power_w = v.get("max_charge_power")
        snap.max_discharge_power_w = v.get("max_discharge_power")
        rs = _as_int(v.get("rs485_control_mode"))
        snap.rs485_control_on = rs == RS485_CONTROL_ENABLE if rs is not None else None

        self._accumulate_savings(snap)
        return snap

    def _accumulate_savings(self, snap: MarstekSnapshot) -> None:
        """Add to the savings total using the delta of the device counters."""
        charge = snap.charge_energy_kwh
        discharge = snap.discharge_energy_kwh
        last_c, last_d = self._last_charge_kwh, self._last_discharge_kwh
        self._last_charge_kwh = charge
        self._last_discharge_kwh = discharge
        if last_c is None or last_d is None:
            self._savings_started_at = snap.last_seen
            return
        d_charge = charge - last_c
        d_discharge = discharge - last_d
        # Guard against counter resets / glitches.
        if d_charge < 0 or d_discharge < 0:
            return
        self._savings_eur += d_discharge * self._import_price - d_charge * self._export_price


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None
