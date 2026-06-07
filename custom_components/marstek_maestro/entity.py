"""Shared base entity for Marstek Maestro."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_BLE_MAC,
    CONF_DEVICE,
    CONF_FIRMWARE,
    CONF_NAME,
    CONF_WIFI_MAC,
    DOMAIN,
    MANUFACTURER,
)
from .coordinator import MarstekCoordinator


class MarstekEntity(CoordinatorEntity[MarstekCoordinator]):
    """Base class — shared DeviceInfo + availability wiring."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MarstekCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._key = key
        ble_mac = entry.data.get(CONF_BLE_MAC) or entry.entry_id
        self._attr_unique_id = f"{ble_mac}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, ble_mac)},
            manufacturer=MANUFACTURER,
            model=entry.data.get(CONF_DEVICE) or "Venus",
            name=entry.data.get(CONF_NAME) or f"Marstek {ble_mac[-6:]}",
            sw_version=str(entry.data.get(CONF_FIRMWARE) or ""),
            connections={("mac", entry.data[CONF_WIFI_MAC])} if entry.data.get(CONF_WIFI_MAC) else set(),
            configuration_url=f"http://{entry.data.get('host')}" if entry.data.get("host") else None,
        )

    @property
    def available(self) -> bool:  # type: ignore[override]
        snapshot = self.coordinator.data
        return super().available and snapshot is not None

    def _snapshot_attr(self, attr: str) -> Any:
        snap = self.coordinator.data
        return getattr(snap, attr, None) if snap is not None else None
