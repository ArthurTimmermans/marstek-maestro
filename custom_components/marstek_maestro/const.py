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

# --- Transport selection
class ConnectionType(StrEnum):
    UDP = "udp"  # Wi-Fi UDP Open API
    MODBUS = "modbus"  # Modbus TCP over the wired Ethernet port


CONF_CONNECTION_TYPE: Final = "connection_type"
DEFAULT_CONNECTION_TYPE: Final = ConnectionType.UDP

# --- Modbus TCP
CONF_MODBUS_PORT: Final = "modbus_port"
CONF_MODBUS_SLAVE: Final = "modbus_slave"
DEFAULT_MODBUS_PORT: Final = 502
DEFAULT_MODBUS_SLAVE: Final = 1
MODBUS_TIMEOUT_S: Final = 4.0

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


# ============================================================================
# Modbus register map — Marstek Venus E v3 (verified against hardware 2026-06)
# Holding registers (FC3). data_type: u16 / i16 / u32 / i32. value = raw * scale.
# Source: community e_v3 map + live verification on a VenusE 3.0.
# ============================================================================

# Each entry: key -> (address, count, data_type, scale)
MODBUS_READ_REGISTERS: Final[dict[str, tuple[int, int, str, float]]] = {
    "battery_power": (30001, 1, "i16", 1.0),          # W, + = charge, - = discharge
    "battery_voltage": (30100, 1, "u16", 0.01),       # V
    "battery_current": (30101, 1, "i16", 0.1),        # A
    "ac_power": (30006, 1, "i16", 1.0),               # W (grid-tie / inverter AC)
    "ac_voltage": (32200, 1, "u16", 0.1),             # V
    "ac_frequency": (32204, 1, "i16", 0.1),           # Hz
    "rated_capacity_kwh": (32105, 1, "u16", 0.001),   # kWh (total/rated)
    "soc": (34002, 1, "u16", 0.1),                    # %
    "cycle_count": (34003, 1, "u16", 1.0),
    "internal_temp": (35000, 1, "i16", 0.1),          # °C
    "total_charge_kwh": (33000, 2, "u32", 0.01),      # kWh, lifetime
    "total_discharge_kwh": (33002, 2, "i32", 0.01),   # kWh, lifetime
    "inverter_state": (35100, 1, "u16", 1.0),
    "user_work_mode": (43000, 1, "u16", 1.0),         # 0 manual / 1 anti-feed / 2 trade
    "force_mode": (42010, 1, "u16", 1.0),             # 0 standby / 1 charge / 2 discharge
    "set_charge_power": (42020, 1, "u16", 1.0),       # W
    "set_discharge_power": (42021, 1, "u16", 1.0),    # W
    "max_charge_power": (44002, 1, "u16", 1.0),       # W
    "max_discharge_power": (44003, 1, "u16", 1.0),    # W
    "rs485_control_mode": (42000, 1, "u16", 1.0),     # 21930 on / 21947 off
    "wifi_rssi": (30303, 1, "i16", -1.0),             # dBm (negate)
}

# Write registers: key -> address
MODBUS_WRITE_REGISTERS: Final[dict[str, int]] = {
    "user_work_mode": 43000,
    "force_mode": 42010,
    "set_charge_power": 42020,
    "set_discharge_power": 42021,
    "max_charge_power": 44002,
    "max_discharge_power": 44003,
    "rs485_control_mode": 42000,
    "charge_to_soc": 42011,
    "backup_function": 41200,
}

# RS485 control-mode magic values (reg 42000)
RS485_CONTROL_ENABLE: Final = 21930
RS485_CONTROL_DISABLE: Final = 21947


class WorkMode(StrEnum):
    """user_work_mode (reg 43000) values."""

    MANUAL = "manual"
    ANTI_FEED = "anti_feed"  # native self-consumption
    TRADE = "trade_mode"


WORK_MODE_TO_REG: Final[dict[WorkMode, int]] = {
    WorkMode.MANUAL: 0,
    WorkMode.ANTI_FEED: 1,
    WorkMode.TRADE: 2,
}
WORK_MODE_FROM_REG: Final[dict[int, WorkMode]] = {v: k for k, v in WORK_MODE_TO_REG.items()}


class ForceMode(StrEnum):
    """force_mode (reg 42010) values."""

    STANDBY = "standby"
    CHARGE = "charge"
    DISCHARGE = "discharge"


FORCE_MODE_TO_REG: Final[dict[ForceMode, int]] = {
    ForceMode.STANDBY: 0,
    ForceMode.CHARGE: 1,
    ForceMode.DISCHARGE: 2,
}
FORCE_MODE_FROM_REG: Final[dict[int, ForceMode]] = {v: k for k, v in FORCE_MODE_TO_REG.items()}

MODBUS_MAX_POWER_W: Final = 2500
