"""Sensor platform for Marstek Maestro."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CONNECTION_TYPE,
    DATA_COORDINATOR,
    DATA_MANAGER,
    DAYS_PER_MONTH,
    DEFAULT_CONNECTION_TYPE,
    DOMAIN,
    PAYBACK_WARMUP_HOURS,
    ConnectionType,
)
from .coordinator import MarstekCoordinator, MarstekSnapshot
from .energy_manager import MarstekEnergyManager
from .entity import MarstekEntity


@dataclass(frozen=True, kw_only=True)
class MarstekSensorDescription(SensorEntityDescription):
    """Sensor description that pulls a value out of a MarstekSnapshot."""

    value_fn: Callable[[MarstekSnapshot], Any]


SENSORS: tuple[MarstekSensorDescription, ...] = (
    # Battery
    MarstekSensorDescription(
        key="soc",
        translation_key="soc",
        name="State of charge",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.soc_pct,
    ),
    MarstekSensorDescription(
        key="battery_power",
        name="Battery power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.battery_power_w,
    ),
    MarstekSensorDescription(
        key="charge_power",
        name="Charge power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.charge_power_w,
    ),
    MarstekSensorDescription(
        key="discharge_power",
        name="Discharge power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.discharge_power_w,
    ),
    MarstekSensorDescription(
        key="battery_temp",
        name="Battery temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.bat_temp_c,
    ),
    MarstekSensorDescription(
        key="battery_remaining",
        name="Battery remaining capacity",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.bat_remaining_kwh,
    ),
    MarstekSensorDescription(
        key="battery_rated",
        name="Battery rated capacity",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.bat_rated_kwh,
    ),
    # Grid + PV power
    MarstekSensorDescription(
        key="ongrid_power",
        name="On-grid power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.ongrid_power_w,
    ),
    MarstekSensorDescription(
        key="offgrid_power",
        name="Off-grid power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.offgrid_power_w,
    ),
    MarstekSensorDescription(
        key="pv_power",
        name="PV power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.pv_power_w,
    ),
    # Firmware-reported cumulative energy
    MarstekSensorDescription(
        key="total_pv_energy",
        name="Total PV energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.total_pv_energy_kwh,
    ),
    MarstekSensorDescription(
        key="total_grid_input_energy",
        name="Total grid input energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.total_grid_input_energy_kwh,
    ),
    MarstekSensorDescription(
        key="total_grid_output_energy",
        name="Total grid output energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.total_grid_output_energy_kwh,
    ),
    MarstekSensorDescription(
        key="total_load_energy",
        name="Total load energy",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda s: s.total_load_energy_kwh,
    ),
    # CT phase powers (Auto/AI only — null otherwise)
    MarstekSensorDescription(
        key="ct_total_power",
        name="CT total power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.ct_total_power_w,
    ),
    # Diagnostics
    MarstekSensorDescription(
        key="rssi",
        name="Wi-Fi RSSI",
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.rssi,
    ),
    MarstekSensorDescription(
        key="last_seen",
        name="Last seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.last_seen,
    ),
    MarstekSensorDescription(
        key="firmware_version",
        name="Firmware version",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.firmware or None,
    ),
    MarstekSensorDescription(
        key="ssid",
        name="Wi-Fi SSID",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.ssid,
    ),
    MarstekSensorDescription(
        key="energy_unit_quirk",
        name="Energy unit quirk active",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: "yes" if s.energy_unit_quirk_active else "no",
    ),
)


# Modbus transport exposes a different, richer set (voltage/current/AC/freq) and
# uses the device's own energy counters. Built from the same snapshot fields.
MODBUS_SENSORS: tuple[MarstekSensorDescription, ...] = (
    MarstekSensorDescription(
        key="soc",
        name="State of charge",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.soc_pct,
    ),
    MarstekSensorDescription(
        key="battery_power",
        name="Battery power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.battery_power_w,
    ),
    MarstekSensorDescription(
        key="charge_power",
        name="Charge power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.charge_power_w,
    ),
    MarstekSensorDescription(
        key="discharge_power",
        name="Discharge power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.discharge_power_w,
    ),
    MarstekSensorDescription(
        key="battery_voltage",
        name="Battery voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.battery_voltage_v,
    ),
    MarstekSensorDescription(
        key="battery_current",
        name="Battery current",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.battery_current_a,
    ),
    MarstekSensorDescription(
        key="ac_power",
        name="AC power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.ac_power_w,
    ),
    MarstekSensorDescription(
        key="ac_voltage",
        name="AC voltage",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.ac_voltage_v,
    ),
    MarstekSensorDescription(
        key="ac_frequency",
        name="AC frequency",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.ac_frequency_hz,
    ),
    MarstekSensorDescription(
        key="battery_temp",
        name="Battery temperature",
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.bat_temp_c,
    ),
    MarstekSensorDescription(
        key="battery_rated",
        name="Battery rated capacity",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.bat_rated_kwh,
    ),
    MarstekSensorDescription(
        key="battery_remaining",
        name="Battery remaining capacity",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: s.bat_remaining_kwh,
    ),
    MarstekSensorDescription(
        key="cycle_count",
        name="Battery cycle count",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.cycle_count,
    ),
    MarstekSensorDescription(
        key="work_mode",
        name="Work mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.work_mode,
    ),
    MarstekSensorDescription(
        key="force_mode",
        name="Force mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.force_mode,
    ),
    MarstekSensorDescription(
        key="rssi",
        name="Wi-Fi RSSI",
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.rssi,
    ),
    MarstekSensorDescription(
        key="last_seen",
        name="Last seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.last_seen,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Marstek sensors (transport-aware)."""
    bundle = hass.data[DOMAIN][entry.entry_id]
    coordinator = bundle[DATA_COORDINATOR]
    is_modbus = (
        entry.data.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE) == ConnectionType.MODBUS
    )

    descriptions = MODBUS_SENSORS if is_modbus else SENSORS
    entities: list[SensorEntity] = [MarstekSensor(coordinator, entry, d) for d in descriptions]
    entities.append(_ChargeEnergySensor(coordinator, entry))
    entities.append(_DischargeEnergySensor(coordinator, entry))
    if not is_modbus:
        manager: MarstekEnergyManager = bundle[DATA_MANAGER]
        entities.append(_ManagerStateSensor(coordinator, manager, entry))
    entities.append(_CostSavingsSensor(coordinator, entry))
    entities.append(_BatteryBalanceSensor(coordinator, entry))
    entities.append(_PaybackMonthsSensor(coordinator, entry))

    async_add_entities(entities)


class MarstekSensor(MarstekEntity, SensorEntity):
    """Generic snapshot-backed sensor."""

    entity_description: MarstekSensorDescription

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        entry: ConfigEntry,
        description: MarstekSensorDescription,
    ) -> None:
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        snap = self.coordinator.data
        if snap is None:
            return None
        return self.entity_description.value_fn(snap)


# --- Derived energy sensors with RestoreEntity ------------------------------


class _DerivedEnergySensorBase(MarstekEntity, SensorEntity, RestoreEntity):
    """Base for the two derived energy accumulators."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3

    async def async_added_to_hass(self) -> None:
        """Restore the last recorded value and seed the coordinator's accumulator."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None or last.state in (None, "unknown", "unavailable"):
            return
        try:
            value = float(last.state)
        except (TypeError, ValueError):
            return
        self._restore_into_coordinator(value)

    def _restore_into_coordinator(self, value: float) -> None:
        raise NotImplementedError


class _ChargeEnergySensor(_DerivedEnergySensorBase):
    _attr_name = "Charge energy"

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "charge_energy")

    def _restore_into_coordinator(self, value: float) -> None:
        self.coordinator.restore_charge_energy(value)

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.data
        return None if snap is None else snap.charge_energy_kwh


class _DischargeEnergySensor(_DerivedEnergySensorBase):
    _attr_name = "Discharge energy"

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "discharge_energy")

    def _restore_into_coordinator(self, value: float) -> None:
        self.coordinator.restore_discharge_energy(value)

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.data
        return None if snap is None else snap.discharge_energy_kwh


class _ManagerStateSensor(MarstekEntity, SensorEntity):
    """Reflects the energy manager's current state for visibility in HA."""

    _attr_name = "Manager state"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        manager: MarstekEnergyManager,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "manager_state")
        self._manager = manager

    @property
    def native_value(self) -> str:
        return self._manager.state


# --- Economics sensors -------------------------------------------------------


class _CostSavingsSensor(MarstekEntity, SensorEntity, RestoreEntity):
    """Cumulative money saved by the battery.

    Accumulated in the coordinator as discharge*import - charge*export, with
    the running total + its start time restored across restarts so the payback
    estimate survives a reboot.
    """

    _attr_name = "Cost savings"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _ATTR_STARTED_AT = "savings_started_at"

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "cost_savings")
        self._attr_native_unit_of_measurement = coordinator.currency

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None or last.state in (None, "unknown", "unavailable"):
            return
        try:
            value = float(last.state)
        except (TypeError, ValueError):
            return
        started_at: datetime | None = None
        raw_started = last.attributes.get(self._ATTR_STARTED_AT)
        if raw_started:
            started_at = dt_util.parse_datetime(raw_started)
        self.coordinator.restore_savings(value, started_at)

    @property
    def native_value(self) -> float:
        return round(self.coordinator.savings_eur, 4)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        started = self.coordinator.savings_started_at
        return {self._ATTR_STARTED_AT: started.isoformat() if started else None}


class _BatteryBalanceSensor(MarstekEntity, SensorEntity):
    """Remaining balance to break even: purchase_cost - savings.

    Starts positive (the price you paid), counts down to zero at break-even,
    and goes negative once the battery has saved more than it cost (net gain).
    """

    _attr_name = "Battery balance"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "battery_balance")
        self._attr_native_unit_of_measurement = coordinator.currency

    @property
    def native_value(self) -> float:
        return round(self.coordinator.battery_cost - self.coordinator.savings_eur, 2)


class _PaybackMonthsSensor(MarstekEntity, SensorEntity):
    """Estimated months until the battery pays for itself.

    Uses the average daily savings since tracking began and extrapolates the
    remaining balance. Returns None (unknown) until there's enough data, 0 once
    the battery has broken even, and exposes a `reason` attribute so the user
    always knows *why* a value is or isn't shown.
    """

    _attr_name = "Payback time"
    _attr_native_unit_of_measurement = "months"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "payback_months")

    def _compute(self) -> tuple[float | None, str, float]:
        """Return (months_or_None, reason, elapsed_days)."""
        cost = self.coordinator.battery_cost
        savings = self.coordinator.savings_eur
        started = self.coordinator.savings_started_at

        if cost <= 0:
            return None, "Set the battery purchase cost", 0.0
        balance = cost - savings
        if balance <= 0:
            return 0.0, "Battery has paid for itself", 0.0
        if started is None or savings <= 0:
            return None, "Waiting for savings to accrue (check prices + that energy is flowing)", 0.0
        elapsed_days = (dt_util.utcnow() - started).total_seconds() / 86400.0
        if elapsed_days < (PAYBACK_WARMUP_HOURS / 24.0):
            hrs = elapsed_days * 24.0
            return None, f"Collecting data ({hrs:.1f}h of ~{PAYBACK_WARMUP_HOURS:.0f}h)", elapsed_days
        avg_daily = savings / elapsed_days
        if avg_daily <= 0:
            return None, "No net savings yet", elapsed_days
        months = round(balance / avg_daily / DAYS_PER_MONTH, 1)
        note = "Estimate is rough until a few days of data" if elapsed_days < 3 else "OK"
        return months, note, elapsed_days

    @property
    def native_value(self) -> float | None:
        return self._compute()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        value, reason, elapsed_days = self._compute()
        savings = self.coordinator.savings_eur
        avg_daily = savings / elapsed_days if elapsed_days > 0 else None
        return {
            "reason": reason,
            "battery_cost": round(self.coordinator.battery_cost, 2),
            "total_savings": round(savings, 2),
            "days_tracked": round(elapsed_days, 2),
            "average_daily_savings": round(avg_daily, 4) if avg_daily is not None else None,
        }
