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
    DATA_CLIENT,
    DATA_COORDINATOR,
    DEFAULT_BATTERY_COST,
    DEFAULT_EXPORT_PRICE,
    DEFAULT_IMPORT_PRICE,
    DOMAIN,
)
from .coordinator import MarstekCoordinator
from .entity import MarstekEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: MarstekCoordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]
    client: MarstekClient = hass.data[DOMAIN][entry.entry_id][DATA_CLIENT]
    currency = coordinator.currency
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
