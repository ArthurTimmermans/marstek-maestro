"""Switch entities for Marstek Maestro: manager enable, panel LED, BLE advertising."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .api import MarstekClient, MarstekError
from .car_exclusion import CarExclusionController
from .const import (
    DATA_CAR_EXCLUSION,
    DATA_CLIENT,
    DATA_COORDINATOR,
    DATA_MANAGER,
    DOMAIN,
)
from .coordinator import MarstekCoordinator
from .energy_manager import MarstekEnergyManager
from .entity import MarstekEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    coordinator: MarstekCoordinator = bundle[DATA_COORDINATOR]
    client: MarstekClient = bundle[DATA_CLIENT]
    manager: MarstekEnergyManager = bundle[DATA_MANAGER]
    car_exclusion: CarExclusionController = bundle[DATA_CAR_EXCLUSION]

    async_add_entities(
        [
            MarstekManagerEnableSwitch(coordinator, manager, entry),
            MarstekCarExclusionSwitch(coordinator, car_exclusion, entry),
            MarstekPanelLedSwitch(coordinator, client, entry),
            MarstekBleAdvSwitch(coordinator, client, entry),
        ]
    )


class MarstekManagerEnableSwitch(MarstekEntity, SwitchEntity, RestoreEntity):
    """Gates the energy manager. When off, returns the device to Auto exactly once."""

    _attr_name = "Manager enable"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        manager: MarstekEnergyManager,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "manager_enable")
        self._manager = manager
        self._is_on = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        restored_on = last is not None and last.state == "on"
        self._is_on = restored_on
        if restored_on:
            await self._manager.async_set_enabled(True)

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._is_on = True
        self.async_write_ha_state()
        await self._manager.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._is_on = False
        self.async_write_ha_state()
        await self._manager.async_set_enabled(False)


class MarstekCarExclusionSwitch(MarstekEntity, SwitchEntity, RestoreEntity):
    """Gates the car-exclusion controller (battery covers house, grid covers car)."""

    _attr_name = "Exclude car from battery"
    _attr_icon = "mdi:car-electric"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        controller: CarExclusionController,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "car_exclusion_enable")
        self._controller = controller
        self._is_on = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        restored_on = last is not None and last.state == "on"
        self._is_on = restored_on
        if restored_on:
            await self._controller.async_set_enabled(True)

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._is_on = True
        self.async_write_ha_state()
        await self._controller.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._is_on = False
        self.async_write_ha_state()
        await self._controller.async_set_enabled(False)


class MarstekPanelLedSwitch(MarstekEntity, SwitchEntity):
    """Toggles the panel LED via Led.Ctrl."""

    _attr_name = "Panel LED"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekClient,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "panel_led")
        self._client = client
        # Device doesn't expose current LED state in any polled method; we
        # remember the last commanded value here. Defaults to None (unknown).
        self._is_on: bool | None = None

    @property
    def is_on(self) -> bool | None:
        return self._is_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, on: bool) -> None:
        try:
            await self._client.led_ctrl(on=on)
        except MarstekError as exc:
            raise HomeAssistantError(f"Failed to set LED: {exc}") from exc
        self._is_on = on
        self.async_write_ha_state()


class MarstekBleAdvSwitch(MarstekEntity, SwitchEntity):
    """Toggles BLE advertising via Ble.Adv (spec inversion handled in api.py)."""

    _attr_name = "BLE advertising"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekClient,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "ble_advertising")
        self._client = client
        self._is_on: bool | None = None

    @property
    def is_on(self) -> bool | None:
        # Best-effort: BLE.GetStatus has a "state" field but the spec doesn't
        # link it to advertising state. Fall back to last commanded value.
        if self._is_on is not None:
            return self._is_on
        snap = self.coordinator.data
        if snap is None or snap.ble_state is None:
            return None
        return snap.ble_state == "connect"

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, enabled: bool) -> None:
        try:
            await self._client.ble_adv(enabled=enabled)
        except MarstekError as exc:
            raise HomeAssistantError(f"Failed to set BLE advertising: {exc}") from exc
        self._is_on = enabled
        self.async_write_ha_state()
