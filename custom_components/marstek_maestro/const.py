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

# Safety
# Read-only mode: never send ANY command to the device. Only the sensor
# platform is loaded; controllers can't be enabled; the unload "return to Auto"
# write is skipped; the set_passive service is rejected. For firmware whose UDP
# Open API wedges on writes, this keeps monitoring stable.
CONF_READ_ONLY: Final = "read_only"
DEFAULT_READ_ONLY: Final = False

# Economics
CONF_CURRENCY: Final = "currency"

# Car exclusion ("battery covers house, grid covers car")
CONF_CAR_POWER_ENTITY: Final = "car_power_entity"
CONF_CAR_THRESHOLD_W: Final = "car_charging_threshold_w"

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
# How long savings must accrue before a (rough) payback estimate is shown.
# Below this the average is too noisy to extrapolate; the sensor reports why.
PAYBACK_WARMUP_HOURS: Final = 2.0

# Car-exclusion control tuning
DEFAULT_CAR_THRESHOLD_W: Final = 100  # car drawing more than this == "charging"
CAR_EXCL_OFF_FACTOR: Final = 0.5  # hysteresis: stop excluding below threshold*this
CAR_EXCL_GAIN: Final = 0.7  # proportional gain on (grid - car) error
CAR_EXCL_DEADBAND_W: Final = 50  # don't rewrite the setpoint for changes smaller than this
CAR_EXCL_MIN_WRITE_INTERVAL_S: Final = 30  # min seconds between device writes
CAR_EXCL_REAPPLY_S: Final = 60  # refresh the Passive setpoint at least this often
CAR_EXCL_CD_TIME_S: Final = 300  # Passive countdown; auto-reverts if HA stops refreshing

# Car-exclusion state strings (diagnostic sensor)
CAR_EXCL_DISABLED: Final = "disabled"
CAR_EXCL_IDLE: Final = "idle"  # enabled but car not charging (battery in native Auto)
CAR_EXCL_CONTROLLING: Final = "controlling"
CAR_EXCL_FAILSAFE: Final = "failsafe"

# --- Storage / runtime keys
DATA_COORDINATOR: Final = "coordinator"
DATA_CLIENT: Final = "client"
DATA_MANAGER: Final = "manager"
DATA_CAR_EXCLUSION: Final = "car_exclusion"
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
