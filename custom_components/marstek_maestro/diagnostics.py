"""Diagnostics support for Marstek Maestro.

Lets the user click "Download Diagnostics" on the integration (or device) and
get a JSON dump of the raw API payloads plus the normalised snapshot. This is
the reliable way to capture what the battery actually returns — Home Assistant
does the polling, so it works regardless of the user's network topology.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DATA_COORDINATOR, DATA_MANAGER, DOMAIN
from .coordinator import MarstekCoordinator

# Redact identifying info but KEEP the API payloads and the port (needed for
# debugging). The raw battery fields (bat_power, soc, …) are not sensitive.
TO_REDACT = {
    "host",
    "ip",
    "ble_mac",
    "wifi_mac",
    "wifi_name",
    "ssid",
    "sta_ip",
    "sta_gate",
    "sta_dns",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    bundle = hass.data[DOMAIN][entry.entry_id]
    coordinator: MarstekCoordinator = bundle[DATA_COORDINATOR]
    manager = bundle.get(DATA_MANAGER)
    snap = coordinator.data

    snapshot_dump: dict[str, Any] | None = None
    raw_dump: dict[str, Any] | None = None
    if snap is not None:
        full = asdict(snap)
        raw_dump = async_redact_data(full.pop("raw", {}) or {}, TO_REDACT)
        # Drop noisy / non-serialisable bits, keep the values that matter for debugging.
        full.pop("last_seen", None)
        snapshot_dump = async_redact_data(full, TO_REDACT)

    out: dict[str, Any] = {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "controllers": {
            "manager_state": getattr(manager, "state", None),
        },
        "raw_api_payloads": raw_dump,
        "normalised_snapshot": snapshot_dump,
    }
    # UDP-only diagnostics (the Modbus coordinator doesn't have these).
    device_meta = getattr(coordinator, "_device_meta", None)
    if device_meta is not None:
        out["device_meta"] = async_redact_data(dict(device_meta), TO_REDACT)
    if hasattr(coordinator, "_quirk_setting"):
        out["energy_unit_quirk"] = {
            "setting": coordinator._quirk_setting,
            "active": getattr(coordinator, "_quirk_active", None),
            "decided": getattr(coordinator, "_quirk_decided", None),
        }
    return out
