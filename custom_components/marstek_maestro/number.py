"""Number entities for Marstek Maestro: passive setpoint, DOD, manager bounds."""

from __future__ import annotations

import logging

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
    async_add_entities(
        [
            PassivePowerNumber(coordinator, entry),
            PassiveDurationNumber(coordinator, entry),
            DodNumber(coordinator, client, entry),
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
