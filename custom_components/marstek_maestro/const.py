"""Constants for the Marstek Maestro integration."""

from __future__ import annotations

from enum import StrEnum
from typing import Final

DOMAIN: Final = "marstek_maestro"
MANUFACTURER: Final = "Marstek"

PLATFORMS: Final = ("sensor", "select", "switch", "number", "button")

# --- Networking
DEFAULT_PORT: Final = 30000
DEFAULT_BROADCAST: Final = "255.255.255.255"
DISCOVERY_TIMEOUT_S: Final = 5.0
REQUEST_TIMEOUT_S: Final = 2.0
REQUEST_RETRIES: Final = 3
RETRY_BACKOFF_BASE_S: Final = 2.0

# --- Polling (Q008)
POLL_BASE_S: Final = 60
POLL_SLOW_RATIO: Final = 5  # slow tier runs every Nth tick
MIN_POLL_INTERVAL_S: Final = 60  # never below this

# --- Firmware floor (Q005)
MIN_FIRMWARE_VERSION: Final = 148

# --- Config / options keys
CONF_HOST: Final = "host"
CONF_PORT: Final = "port"
CONF_NAME: Final = "name"
CONF_DEVICE: Final = "device"
CONF_BLE_MAC: Final = "ble_mac"
CONF_WIFI_MAC: Final = "wifi_mac"
CONF_FIRMWARE: Final = "firmware"

CONF_POLL_INTERVAL_S: Final = "poll_interval_s"
CONF_ENERGY_UNIT_QUIRK: Final = "energy_unit_quirk"
CONF_PV_FORECAST_ENTITY: Final = "pv_forecast_entity"
CONF_GRID_POWER_ENTITY: Final = "grid_power_entity"
CONF_MANAGER_MIN_SOC: Final = "manager_min_soc"
CONF_MANAGER_MAX_SOC: Final = "manager_max_soc"
CONF_MANAGER_MAX_CHARGE_W: Final = "manager_max_charge_w"
CONF_MANAGER_MAX_DISCHARGE_W: Final = "manager_max_discharge_w"
CONF_MANAGER_STALE_TIMEOUT_S: Final = "manager_stale_timeout_s"
CONF_MANAGER_DEADBAND_KWH: Final = "manager_deadband_kwh"
CONF_MANAGER_MIN_DWELL_S: Final = "manager_min_dwell_s"

# Economics
CONF_CURRENCY: Final = "currency"

# Defaults (Q018)
DEFAULT_ENERGY_UNIT_QUIRK: Final = "auto"
DEFAULT_MANAGER_MIN_SOC: Final = 20
DEFAULT_MANAGER_MAX_SOC: Final = 95
DEFAULT_MANAGER_MAX_CHARGE_W: Final = 2500
DEFAULT_MANAGER_MAX_DISCHARGE_W: Final = 2500
DEFAULT_MANAGER_STALE_TIMEOUT_S: Final = 300
DEFAULT_MANAGER_DEADBAND_KWH: Final = 0.5
DEFAULT_MANAGER_MIN_DWELL_S: Final = 600  # 10 min

# Economics defaults (all user-adjustable via number entities / options)
DEFAULT_CURRENCY: Final = "EUR"
DEFAULT_IMPORT_PRICE: Final = 0.25  # cost per kWh imported from the grid
DEFAULT_EXPORT_PRICE: Final = 0.05  # revenue per kWh exported to the grid
DEFAULT_BATTERY_COST: Final = 0.0  # one-time purchase price of the battery
# Average days per month, for the payback-time estimate.
DAYS_PER_MONTH: Final = 30.44

# --- Storage / runtime keys
DATA_COORDINATOR: Final = "coordinator"
DATA_CLIENT: Final = "client"
DATA_MANAGER: Final = "manager"
DATA_UNSUBS: Final = "unsubs"

# --- Service names
SERVICE_SET_PASSIVE: Final = "set_passive"
ATTR_CONFIG_ENTRY_ID: Final = "config_entry_id"
ATTR_POWER_W: Final = "power_w"
ATTR_DURATION_S: Final = "duration_s"

# --- Mode enum (matches ES.SetMode 'mode' values exactly)
class Mode(StrEnum):
    AUTO = "Auto"
    AI = "AI"
    MANUAL = "Manual"
    PASSIVE = "Passive"
    UPS = "UPS"


# --- Manager-state strings (for the diagnostic sensor)
MANAGER_STATE_DISABLED: Final = "disabled"
MANAGER_STATE_IDLE: Final = "idle"
MANAGER_STATE_CHARGING: Final = "charging"
MANAGER_STATE_DISCHARGING: Final = "discharging"
MANAGER_STATE_FAILSAFE: Final = "failsafe"

# --- Wh-quirk detection threshold (Q006)
# Venus E v3 rated_capacity in correct Wh ≈ 5120. If the device reports < 100 we
# assume it sent kWh-as-Wh.
WH_QUIRK_THRESHOLD: Final = 100
