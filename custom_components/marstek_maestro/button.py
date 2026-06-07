"""Button entity: Apply Passive setpoint now."""

from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import MarstekClient, MarstekError
from .const import CONF_BLE_MAC, DATA_CLIENT, DATA_COORDINATOR, DOMAIN, Mode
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
    async_add_entities([ApplyPassiveNowButton(coordinator, client, entry)])


class ApplyPassiveNowButton(MarstekEntity, ButtonEntity):
    """One-shot: apply the current passive_power_w + passive_duration_s values."""

    _attr_name = "Apply passive setpoint now"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: MarstekCoordinator,
        client: MarstekClient,
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator, entry, "apply_passive_now")
        self._client = client

    async def async_press(self) -> None:
        registry = er.async_get(self.hass)
        ble_mac = self._entry.data.get(CONF_BLE_MAC) or self._entry.entry_id
        power_id = registry.async_get_entity_id("number", DOMAIN, f"{ble_mac}_passive_power_w")
        duration_id = registry.async_get_entity_id("number", DOMAIN, f"{ble_mac}_passive_duration_s")
        if not power_id or not duration_id:
            raise HomeAssistantError("Passive setpoint entities are missing — cannot apply.")

        power_state = self.hass.states.get(power_id)
        duration_state = self.hass.states.get(duration_id)
        if power_state is None or duration_state is None:
            raise HomeAssistantError("Passive setpoint values not yet available.")

        try:
            power_w = int(float(power_state.state))
            duration_s = int(float(duration_state.state))
        except (TypeError, ValueError) as exc:
            raise HomeAssistantError(f"Passive setpoint values invalid: {exc}") from exc

        try:
            await self._client.es_set_mode(
                Mode.PASSIVE, {"power": power_w, "cd_time": duration_s}
            )
        except MarstekError as exc:
            raise HomeAssistantError(f"Failed to apply passive setpoint: {exc}") from exc

        await self.coordinator.async_request_refresh()
