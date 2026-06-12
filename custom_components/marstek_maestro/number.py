"""Number entities for Marstek Maestro: passive setpoint, DOD, manager bounds."""

from __future__ import annotations

import logging
from collections.abc import Callable

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfPower,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .api import MarstekClient, MarstekError
from .const import (
    CONF_CONNECTION_TYPE,
    DATA_CLIENT,
    DATA_COORDINATOR,
    DEFAULT_BATTERY_COST,
    DEFAULT_CONNECTION_TYPE,
    DEFAULT_EXPORT_PRICE,
    DEFAULT_IMPORT_PRICE,
    DOMAIN,
    MODBUS_MAX_POWER_W,
    ConnectionType,
)
from .coordinator import MarstekCoordinator
from .entity import MarstekEntity
from .modbus_client import MarstekModbusClient, MarstekModbusError

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
    client = hass.data[DOMAIN][entry.entry_id][DATA_CLIENT]
    currency = coordinator.currency
    is_modbus = (
        entry.data.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE) == ConnectionType.MODBUS
    )

    economics = [
        EconomicsNumber(
            coordinator,
            entry,
            key="grid_import_price",
            name="Grid import price",
            default=DEFAULT_IMPORT_PRICE,
            minimum=0.0,
            maximum=5.0,
            step=0.001,
            unit=f"{currency}/kWh",
            setter=coordinator.set_import_price,
        ),
        EconomicsNumber(
            coordinator,
            entry,
            key="grid_export_price",
            name="Grid export price",
            default=DEFAULT_EXPORT_PRICE,
            minimum=0.0,
            maximum=5.0,
            step=0.001,
            unit=f"{currency}/kWh",
            setter=coordinator.set_export_price,
        ),
        EconomicsNumber(
            coordinator,
            entry,
            key="battery_purchase_cost",
            name="Battery purchase cost",
            default=DEFAULT_BATTERY_COST,
            minimum=0.0,
            maximum=100000.0,
            step=1.0,
            unit=currency,
            setter=coordinator.set_battery_cost,
        ),
    ]

    if is_modbus:
        async_add_entities(
            [
                ModbusPowerNumber(coordinator, client, entry, "set_charge_power",
                                  "Forced charge power", client.async_set_charge_power,
                                  lambda s: s.set_charge_power_w),
                ModbusPowerNumber(coordinator, client, entry, "set_discharge_power",
                                  "Forced discharge power", client.async_set_discharge_power,
                                  lambda s: s.set_discharge_power_w),
                ModbusPowerNumber(coordinator, client, entry, "max_charge_power",
                                  "Max charge power", client.async_set_max_charge_power,
                                  lambda s: s.max_charge_power_w),
                ModbusPowerNumber(coordinator, client, entry, "max_discharge_power",
                                  "Max discharge power", client.async_set_max_discharge_power,
                                  lambda s: s.max_discharge_power_w),
                *economics,
            ]
        )
        return

    async_add_entities(
        [
            PassivePowerNumber(coordinator, entry),
            PassiveDurationNumber(coordinator, entry),
            DodNumber(coordinator, client, entry),
            EconomicsNumber(
                coordinator,
                entry,
                key="grid_import_price",
                name="Grid import price",
                default=DEFAULT_IMPORT_PRICE,
                minimum=0.0,
                maximum=5.0,
                step=0.001,
                unit=f"{currency}/kWh",
                setter=coordinator.set_import_price,
            ),
            EconomicsNumber(
                coordinator,
                entry,
                key="grid_export_price",
                name="Grid export price",
                default=DEFAULT_EXPORT_PRICE,
                minimum=0.0,
                maximum=5.0,
                step=0.001,
                unit=f"{currency}/kWh",
                setter=coordinator.set_export_price,
            ),
            EconomicsNumber(
                coordinator,
                entry,
                key="battery_purchase_cost",
                name="Battery purchase cost",
                default=DEFAULT_BATTERY_COST,
                minimum=0.0,
                maximum=100000.0,
                step=1.0,
                unit=currency,
                setter=coordinator.set_battery_cost,
            ),
        ]
    )


class _RestoredNumber(MarstekEntity, NumberEntity, RestoreEntity):
    """A simple persisted number — no device write on its own."""

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        entry: ConfigEntry,
        key: str,
        default: float,
    ) -> None:
        super().__init__(coordinator, entry, key)
        self._value: float = default

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None or last.state in (None, "unknown", "unavailable"):
            return
        try:
            self._value = float(last.state)
        except (TypeError, ValueError):
            return

    @property
    def native_value(self) -> float:
        return self._value

    async def async_set_native_value(self, value: float) -> None:
        self._value = float(value)
        self.async_write_ha_state()


class PassivePowerNumber(_RestoredNumber):
    """Passive setpoint power (W). Used by the apply_passive_now button + the service."""

    _attr_name = "Passive setpoint power"
    _attr_native_min_value = -2500
    _attr_native_max_value = 2500
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfPower.WATT

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "passive_power_w", default=0.0)


class PassiveDurationNumber(_RestoredNumber):
    """Passive setpoint duration (s)."""

    _attr_name = "Passive setpoint duration"
    _attr_native_min_value = 1
    _attr_native_max_value = 3600
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "passive_duration_s", default=60.0)


class DodNumber(MarstekEntity, NumberEntity):
    """Depth-of-discharge — writes through DOD.SET on change."""

    _attr_name = "Depth of discharge"
    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 30
    _attr_native_max_value = 88
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekClient,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "dod")
        self._client = client
        self._value: float = 88.0  # device default per spec

    @property
    def native_value(self) -> float:
        return self._value

    async def async_set_native_value(self, value: float) -> None:
        ivalue = int(value)
        try:
            await self._client.dod_set(ivalue)
        except (MarstekError, ValueError) as exc:
            raise HomeAssistantError(f"Failed to set DOD: {exc}") from exc
        self._value = float(ivalue)
        self.async_write_ha_state()


class ModbusPowerNumber(MarstekEntity, NumberEntity):
    """A Modbus power-setpoint register (W). Writes via the Modbus client.

    Current value comes from the polled snapshot, so it reflects the device.
    """

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG
    _attr_native_min_value = 0
    _attr_native_max_value = MODBUS_MAX_POWER_W
    _attr_native_step = 50
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = "power"

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekModbusClient,
        entry: ConfigEntry,
        key: str,
        name: str,
        setter,  # Callable[[int], Awaitable[None]]
        value_fn: Callable[[object], float | None],
    ) -> None:
        super().__init__(coordinator, entry, key)
        self._client = client
        self._attr_name = name
        self._setter = setter
        self._value_fn = value_fn

    @property
    def native_value(self) -> float | None:
        snap = self.coordinator.data
        return None if snap is None else self._value_fn(snap)

    async def async_set_native_value(self, value: float) -> None:
        try:
            await self._client.async_enable_control(True)
            await self._setter(int(value))
        except MarstekModbusError as exc:
            raise HomeAssistantError(f"Failed to set {self._attr_name}: {exc}") from exc
        await self.coordinator.async_request_refresh()


class EconomicsNumber(MarstekEntity, NumberEntity, RestoreEntity):
    """A user-set economic input (price / cost) pushed into the coordinator.

    Restored across restarts, and re-pushed to the coordinator both on restore
    and on every change so the savings accumulator always uses current values.
    """

    _attr_mode = NumberMode.BOX
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        entry: ConfigEntry,
        *,
        key: str,
        name: str,
        default: float,
        minimum: float,
        maximum: float,
        step: float,
        unit: str,
        setter: Callable[[float], None],
    ) -> None:
        super().__init__(coordinator, entry, key)
        self._attr_name = name
        self._attr_native_min_value = minimum
        self._attr_native_max_value = maximum
        self._attr_native_step = step
        self._attr_native_unit_of_measurement = unit
        self._value = default
        self._setter = setter

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state not in (None, "unknown", "unavailable"):
            try:
                self._value = float(last.state)
            except (TypeError, ValueError):
                pass
        # Push the (restored or default) value into the coordinator immediately.
        self._setter(self._value)

    @property
    def native_value(self) -> float:
        return self._value

    async def async_set_native_value(self, value: float) -> None:
        self._value = float(value)
        self._setter(self._value)
        self.async_write_ha_state()
