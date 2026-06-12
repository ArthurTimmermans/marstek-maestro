"""Operating-mode select for Marstek Maestro."""

from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import MarstekClient, MarstekError
from .const import (
    CONF_CONNECTION_TYPE,
    DATA_CLIENT,
    DATA_COORDINATOR,
    DEFAULT_CONNECTION_TYPE,
    DOMAIN,
    ConnectionType,
    ForceMode,
    Mode,
    WorkMode,
)
from .coordinator import MarstekCoordinator
from .entity import MarstekEntity
from .modbus_client import MarstekModbusClient, MarstekModbusError

_LOGGER = logging.getLogger(__name__)

# Per-mode default config payloads — minimum required for ES.SetMode to succeed
# on an enable-only mode change. Manual/Passive use their own configured values
# (number entities + service) so they aren't selectable via this entity.
_ENABLE_ONLY_MODES = {Mode.AUTO, Mode.AI, Mode.UPS}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    bundle = hass.data[DOMAIN][entry.entry_id]
    coordinator = bundle[DATA_COORDINATOR]
    client = bundle[DATA_CLIENT]
    is_modbus = (
        entry.data.get(CONF_CONNECTION_TYPE, DEFAULT_CONNECTION_TYPE) == ConnectionType.MODBUS
    )
    if is_modbus:
        async_add_entities(
            [
                ModbusWorkModeSelect(coordinator, client, entry),
                ModbusForceModeSelect(coordinator, client, entry),
            ]
        )
    else:
        async_add_entities([MarstekModeSelect(coordinator, client, entry)])


class MarstekModeSelect(MarstekEntity, SelectEntity):
    """Selects between Auto / AI / UPS via ES.SetMode.

    Manual and Passive modes are reached via their dedicated controls (the
    Passive setpoint number, the apply_passive_now button, and the service).
    They still appear in the options list so users see the current mode when
    set externally, but selecting them here is a no-op with a clear log.
    """

    _attr_name = "Operating mode"
    _attr_options = [m.value for m in Mode]

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekClient,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "operating_mode")
        self._client = client

    @property
    def current_option(self) -> str | None:
        snap = self.coordinator.data
        if snap is None or snap.mode is None:
            return None
        return snap.mode.value

    async def async_select_option(self, option: str) -> None:
        try:
            mode = Mode(option)
        except ValueError as exc:
            raise HomeAssistantError(f"Unknown mode: {option}") from exc

        if mode not in _ENABLE_ONLY_MODES:
            _LOGGER.info(
                "Mode %s requires a setpoint; use the Passive number / Manual config / "
                "marstek_maestro.set_passive service instead. Ignoring select change.",
                mode.value,
            )
            return

        try:
            await self._client.es_set_mode(mode, {"enable": 1})
        except MarstekError as exc:
            raise HomeAssistantError(f"Failed to set mode {mode.value}: {exc}") from exc

        await self.coordinator.async_request_refresh()


class ModbusWorkModeSelect(MarstekEntity, SelectEntity):
    """Work mode (Modbus reg 43000): manual / anti_feed / trade_mode."""

    _attr_name = "Work mode"
    _attr_options = [m.value for m in WorkMode]

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekModbusClient,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "work_mode")
        self._client = client

    @property
    def current_option(self) -> str | None:
        snap = self.coordinator.data
        return None if snap is None else snap.work_mode

    async def async_select_option(self, option: str) -> None:
        try:
            mode = WorkMode(option)
        except ValueError as exc:
            raise HomeAssistantError(f"Unknown work mode: {option}") from exc
        try:
            await self._client.async_enable_control(True)
            await self._client.async_set_work_mode(mode)
        except MarstekModbusError as exc:
            raise HomeAssistantError(f"Failed to set work mode: {exc}") from exc
        await self.coordinator.async_request_refresh()


class ModbusForceModeSelect(MarstekEntity, SelectEntity):
    """Force mode (Modbus reg 42010): standby / charge / discharge.

    Uses the set_charge_power / set_discharge_power numbers for the magnitude.
    Requires RS485 control mode, which this enables automatically.
    """

    _attr_name = "Force mode"
    _attr_options = [m.value for m in ForceMode]

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekModbusClient,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "force_mode")
        self._client = client

    @property
    def current_option(self) -> str | None:
        snap = self.coordinator.data
        return None if snap is None else snap.force_mode

    async def async_select_option(self, option: str) -> None:
        try:
            mode = ForceMode(option)
        except ValueError as exc:
            raise HomeAssistantError(f"Unknown force mode: {option}") from exc
        try:
            await self._client.async_enable_control(True)
            await self._client.async_set_force_mode(mode)
        except MarstekModbusError as exc:
            raise HomeAssistantError(f"Failed to set force mode: {exc}") from exc
        await self.coordinator.async_request_refresh()
