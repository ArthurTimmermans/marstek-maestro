"""The Marstek Maestro integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api import MarstekClient, MarstekError
from .car_exclusion import CarExclusionController
from .const import (
    ATTR_CONFIG_ENTRY_ID,
    ATTR_DURATION_S,
    ATTR_POWER_W,
    CONF_HOST,
    CONF_PORT,
    CONF_READ_ONLY,
    DATA_CAR_EXCLUSION,
    DATA_CLIENT,
    DATA_COORDINATOR,
    DATA_MANAGER,
    DATA_UNSUBS,
    DEFAULT_PORT,
    DEFAULT_READ_ONLY,
    DOMAIN,
    PLATFORMS,
    SERVICE_SET_PASSIVE,
    Mode,
)
from .coordinator import MarstekCoordinator
from .energy_manager import MarstekEnergyManager

_LOGGER = logging.getLogger(__name__)

# Cast to the platform enum so HA's typed APIs are happy.
_PLATFORMS: list[Platform] = [Platform(p) for p in PLATFORMS]
# In read-only mode only sensors are loaded — no write controls at all.
_READ_ONLY_PLATFORMS: list[Platform] = [Platform.SENSOR]


def _platforms_for(entry: ConfigEntry) -> list[Platform]:
    if entry.options.get(CONF_READ_ONLY, DEFAULT_READ_ONLY):
        return _READ_ONLY_PLATFORMS
    return _PLATFORMS

_SET_PASSIVE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_POWER_W): vol.All(vol.Coerce(int), vol.Range(min=-2500, max=2500)),
        vol.Required(ATTR_DURATION_S): vol.All(vol.Coerce(int), vol.Range(min=1, max=3600)),
    }
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Marstek Maestro from a config entry."""
    host: str = entry.data[CONF_HOST]
    port: int = entry.data.get(CONF_PORT, DEFAULT_PORT)

    client = MarstekClient(host=host, port=port)
    try:
        await client.connect()
    except MarstekError as exc:
        raise ConfigEntryNotReady(f"Cannot bind UDP socket for {host}:{port}: {exc}") from exc

    coordinator = MarstekCoordinator(hass, entry=entry, client=client)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        await client.aclose()
        raise

    manager = MarstekEnergyManager(hass, entry=entry, coordinator=coordinator, client=client)
    await manager.async_start()

    car_exclusion = CarExclusionController(
        hass, entry=entry, coordinator=coordinator, client=client
    )
    await car_exclusion.async_start()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        DATA_CLIENT: client,
        DATA_COORDINATOR: coordinator,
        DATA_MANAGER: manager,
        DATA_CAR_EXCLUSION: car_exclusion,
        DATA_UNSUBS: [],
    }

    await hass.config_entries.async_forward_entry_setups(entry, _platforms_for(entry))

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    _async_register_services(hass)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Tear down a config entry cleanly."""
    read_only = bool(entry.options.get(CONF_READ_ONLY, DEFAULT_READ_ONLY))
    unload_ok = await hass.config_entries.async_unload_platforms(entry, _platforms_for(entry))
    if not unload_ok:
        return False

    bundle: dict[str, Any] = hass.data[DOMAIN].pop(entry.entry_id, {})
    manager: MarstekEnergyManager | None = bundle.get(DATA_MANAGER)
    car_exclusion: CarExclusionController | None = bundle.get(DATA_CAR_EXCLUSION)
    client: MarstekClient | None = bundle.get(DATA_CLIENT)
    for unsub in bundle.get(DATA_UNSUBS, []):
        unsub()

    if car_exclusion is not None:
        await car_exclusion.async_stop()

    if manager is not None:
        await manager.async_stop()

    if client is not None:
        # Best-effort: hand control back to native Auto before closing — but NEVER
        # in read-only mode (the whole point is to send zero commands).
        if not read_only:
            try:
                await client.es_set_mode(Mode.AUTO, {"enable": 1})
            except MarstekError as exc:  # pragma: no cover - device may be offline
                _LOGGER.debug("Could not return device to Auto on unload: %s", exc)
        await client.aclose()

    if not hass.data[DOMAIN]:
        hass.data.pop(DOMAIN)
        hass.services.async_remove(DOMAIN, SERVICE_SET_PASSIVE)

    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


@callback
def _async_register_services(hass: HomeAssistant) -> None:
    """Register integration-wide services. Safe to call multiple times."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_PASSIVE):
        return

    async def _handle_set_passive(call: ServiceCall) -> None:
        entry_id = call.data[ATTR_CONFIG_ENTRY_ID]
        power_w = call.data[ATTR_POWER_W]
        duration_s = call.data[ATTR_DURATION_S]
        bundle = hass.data.get(DOMAIN, {}).get(entry_id)
        if bundle is None:
            raise ServiceValidationError(f"Unknown config_entry_id: {entry_id}")
        target_entry = hass.config_entries.async_get_entry(entry_id)
        if target_entry is not None and target_entry.options.get(
            CONF_READ_ONLY, DEFAULT_READ_ONLY
        ):
            raise ServiceValidationError(
                "This Marstek Maestro entry is in read-only mode; no commands are sent. "
                "Disable read-only in the integration options to use set_passive."
            )
        client: MarstekClient = bundle[DATA_CLIENT]
        try:
            await client.es_set_mode(
                Mode.PASSIVE,
                {"power": int(power_w), "cd_time": int(duration_s)},
            )
        except MarstekError as exc:
            raise ServiceValidationError(f"Marstek device rejected setpoint: {exc}") from exc

    hass.services.async_register(
        DOMAIN, SERVICE_SET_PASSIVE, _handle_set_passive, schema=_SET_PASSIVE_SCHEMA
    )
