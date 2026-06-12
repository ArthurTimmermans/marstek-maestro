"""Config + options flow for Marstek Maestro."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.helpers import selector
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import MarstekApiError, MarstekClient, MarstekError
from .const import (
    CONF_BLE_MAC,
    CONF_CONNECTION_TYPE,
    CONF_CURRENCY,
    CONF_DEVICE,
    CONF_ENERGY_UNIT_QUIRK,
    CONF_FIRMWARE,
    CONF_GRID_POWER_ENTITY,
    CONF_HOST,
    CONF_MODBUS_PORT,
    CONF_MODBUS_SLAVE,
    CONF_MANAGER_DEADBAND_KWH,
    CONF_MANAGER_MAX_CHARGE_W,
    CONF_MANAGER_MAX_DISCHARGE_W,
    CONF_MANAGER_MAX_SOC,
    CONF_MANAGER_MIN_DWELL_S,
    CONF_MANAGER_MIN_SOC,
    CONF_MANAGER_STALE_TIMEOUT_S,
    CONF_NAME,
    CONF_POLL_INTERVAL_S,
    CONF_PORT,
    CONF_PV_FORECAST_ENTITY,
    CONF_READ_ONLY,
    CONF_WIFI_MAC,
    DEFAULT_CURRENCY,
    DEFAULT_ENERGY_UNIT_QUIRK,
    DEFAULT_MODBUS_PORT,
    DEFAULT_MODBUS_SLAVE,
    DEFAULT_READ_ONLY,
    DEFAULT_MANAGER_DEADBAND_KWH,
    DEFAULT_MANAGER_MAX_CHARGE_W,
    DEFAULT_MANAGER_MAX_DISCHARGE_W,
    DEFAULT_MANAGER_MAX_SOC,
    DEFAULT_MANAGER_MIN_DWELL_S,
    DEFAULT_MANAGER_MIN_SOC,
    DEFAULT_MANAGER_STALE_TIMEOUT_S,
    DEFAULT_PORT,
    DOMAIN,
    MIN_FIRMWARE_VERSION,
    MIN_POLL_INTERVAL_S,
    POLL_BASE_S,
    ConnectionType,
)
from .modbus_client import MarstekModbusClient, MarstekModbusError

_LOGGER = logging.getLogger(__name__)

_MANUAL_KEY = "__manual__"


class MarstekConfigFlow(ConfigFlow, domain=DOMAIN):
    """User-facing config flow."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered: list[Any] = []  # list[DiscoveredDevice]; avoid import cycle in type hint

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the transport first."""
        return self.async_show_menu(step_id="user", menu_options=["udp", "modbus"])

    async def async_step_udp(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """UDP (Wi-Fi) path: broadcast discovery, then show choices."""
        if not self._discovered:
            try:
                self._discovered = await MarstekClient.discover()
            except MarstekError as exc:
                _LOGGER.warning("Discovery failed: %s — falling through to manual entry", exc)
                self._discovered = []

        if not self._discovered:
            return await self.async_step_manual()

        if user_input is None:
            options = {d.ble_mac: f"{d.device} @ {d.ip}" for d in self._discovered}
            options[_MANUAL_KEY] = "Enter IP manually"
            return self.async_show_form(
                step_id="udp",
                data_schema=vol.Schema(
                    {
                        vol.Required(CONF_DEVICE): SelectSelector(
                            SelectSelectorConfig(
                                options=[
                                    selector.SelectOptionDict(value=k, label=v)
                                    for k, v in options.items()
                                ],
                                mode=SelectSelectorMode.LIST,
                            )
                        )
                    }
                ),
            )

        if user_input[CONF_DEVICE] == _MANUAL_KEY:
            return await self.async_step_manual()

        # Pre-fill manual step with the discovered device's IP/port.
        chosen = next(d for d in self._discovered if d.ble_mac == user_input[CONF_DEVICE])
        return await self.async_step_manual(
            user_input={CONF_HOST: chosen.ip, CONF_PORT: DEFAULT_PORT, CONF_NAME: ""}
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manual host/port entry + validation."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                meta = await _probe_device(user_input[CONF_HOST], user_input.get(CONF_PORT, DEFAULT_PORT))
            except _ProbeError as exc:
                errors["base"] = exc.error_key
                placeholders = exc.placeholders
            else:
                ble_mac = str(meta.get("ble_mac", ""))
                if ble_mac:
                    await self.async_set_unique_id(ble_mac)
                    self._abort_if_unique_id_configured()

                name = user_input.get(CONF_NAME) or f"{meta.get('device', 'Marstek')} {ble_mac[-6:]}"
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_CONNECTION_TYPE: ConnectionType.UDP.value,
                        CONF_HOST: user_input[CONF_HOST],
                        CONF_PORT: user_input.get(CONF_PORT, DEFAULT_PORT),
                        CONF_NAME: name,
                        CONF_DEVICE: meta.get("device"),
                        CONF_FIRMWARE: meta.get("ver"),
                        CONF_BLE_MAC: ble_mac,
                        CONF_WIFI_MAC: meta.get("wifi_mac"),
                    },
                )
            return self.async_show_form(
                step_id="manual",
                data_schema=_manual_schema(user_input),
                errors=errors,
                description_placeholders=placeholders,
            )

    async def async_step_modbus(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Modbus TCP (wired Ethernet) path."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST]
            port = int(user_input.get(CONF_MODBUS_PORT, DEFAULT_MODBUS_PORT))
            slave = int(user_input.get(CONF_MODBUS_SLAVE, DEFAULT_MODBUS_SLAVE))
            client = MarstekModbusClient(host=host, port=port, slave=slave)
            try:
                await client.connect()
                values = await client.read_all()
            except MarstekModbusError as exc:
                _LOGGER.debug("Modbus probe failed: %s", exc)
                errors["base"] = "cannot_connect"
            else:
                soc = values.get("soc")
                if soc is None:
                    errors["base"] = "invalid_response"
                else:
                    await self.async_set_unique_id(f"modbus_{host}_{port}")
                    self._abort_if_unique_id_configured()
                    name = user_input.get(CONF_NAME) or f"Marstek Modbus {host}"
                    return self.async_create_entry(
                        title=name,
                        data={
                            CONF_CONNECTION_TYPE: ConnectionType.MODBUS.value,
                            CONF_HOST: host,
                            CONF_MODBUS_PORT: port,
                            CONF_MODBUS_SLAVE: slave,
                            CONF_NAME: name,
                            CONF_DEVICE: "VenusE 3.0",
                        },
                    )
            finally:
                await client.aclose()

        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=(user_input or {}).get(CONF_HOST, "")): str,
                vol.Required(
                    CONF_MODBUS_PORT,
                    default=(user_input or {}).get(CONF_MODBUS_PORT, DEFAULT_MODBUS_PORT),
                ): int,
                vol.Required(
                    CONF_MODBUS_SLAVE,
                    default=(user_input or {}).get(CONF_MODBUS_SLAVE, DEFAULT_MODBUS_SLAVE),
                ): int,
                vol.Optional(CONF_NAME, default=(user_input or {}).get(CONF_NAME, "")): str,
            }
        )
        return self.async_show_form(
            step_id="modbus",
            data_schema=schema,
            errors=errors,
            description_placeholders=placeholders,
        )

        return self.async_show_form(step_id="manual", data_schema=_manual_schema(None))

    @staticmethod
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return MarstekOptionsFlow(entry)


class MarstekOptionsFlow(OptionsFlow):
    """Runtime options flow."""

    def __init__(self, entry: ConfigEntry) -> None:
        self.entry = entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        opts = self.entry.options
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_READ_ONLY,
                    default=bool(opts.get(CONF_READ_ONLY, DEFAULT_READ_ONLY)),
                ): bool,
                vol.Optional(
                    CONF_POLL_INTERVAL_S,
                    default=int(opts.get(CONF_POLL_INTERVAL_S, POLL_BASE_S)),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_POLL_INTERVAL_S, max=600, step=1, mode=NumberSelectorMode.BOX
                    )
                ),
                vol.Optional(
                    CONF_ENERGY_UNIT_QUIRK,
                    default=str(opts.get(CONF_ENERGY_UNIT_QUIRK, DEFAULT_ENERGY_UNIT_QUIRK)),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            selector.SelectOptionDict(value="auto", label="auto"),
                            selector.SelectOptionDict(value="wh", label="wh"),
                            selector.SelectOptionDict(value="kwh", label="kwh"),
                        ],
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(
                    CONF_CURRENCY,
                    default=str(opts.get(CONF_CURRENCY, DEFAULT_CURRENCY)),
                ): str,
                vol.Optional(
                    CONF_PV_FORECAST_ENTITY,
                    default=opts.get(CONF_PV_FORECAST_ENTITY, ""),
                ): EntitySelector(EntitySelectorConfig(domain="sensor")),
                vol.Optional(
                    CONF_GRID_POWER_ENTITY,
                    default=opts.get(CONF_GRID_POWER_ENTITY, ""),
                ): EntitySelector(
                    EntitySelectorConfig(domain="sensor", device_class="power")
                ),
                vol.Optional(
                    CONF_MANAGER_MIN_SOC,
                    default=int(opts.get(CONF_MANAGER_MIN_SOC, DEFAULT_MANAGER_MIN_SOC)),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=100, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MANAGER_MAX_SOC,
                    default=int(opts.get(CONF_MANAGER_MAX_SOC, DEFAULT_MANAGER_MAX_SOC)),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=100, step=1, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MANAGER_MAX_CHARGE_W,
                    default=int(opts.get(CONF_MANAGER_MAX_CHARGE_W, DEFAULT_MANAGER_MAX_CHARGE_W)),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=5000, step=50, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MANAGER_MAX_DISCHARGE_W,
                    default=int(
                        opts.get(CONF_MANAGER_MAX_DISCHARGE_W, DEFAULT_MANAGER_MAX_DISCHARGE_W)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(min=0, max=5000, step=50, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MANAGER_STALE_TIMEOUT_S,
                    default=int(
                        opts.get(CONF_MANAGER_STALE_TIMEOUT_S, DEFAULT_MANAGER_STALE_TIMEOUT_S)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(min=60, max=3600, step=10, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MANAGER_DEADBAND_KWH,
                    default=float(
                        opts.get(CONF_MANAGER_DEADBAND_KWH, DEFAULT_MANAGER_DEADBAND_KWH)
                    ),
                ): NumberSelector(
                    NumberSelectorConfig(min=0.0, max=5.0, step=0.1, mode=NumberSelectorMode.BOX)
                ),
                vol.Optional(
                    CONF_MANAGER_MIN_DWELL_S,
                    default=int(opts.get(CONF_MANAGER_MIN_DWELL_S, DEFAULT_MANAGER_MIN_DWELL_S)),
                ): NumberSelector(
                    NumberSelectorConfig(min=60, max=3600, step=10, mode=NumberSelectorMode.BOX)
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)


# --- helpers ------------------------------------------------------------------


def _manual_schema(prefill: dict[str, Any] | None) -> vol.Schema:
    prefill = prefill or {}
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=prefill.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=prefill.get(CONF_PORT, DEFAULT_PORT)): int,
            vol.Optional(CONF_NAME, default=prefill.get(CONF_NAME, "")): str,
        }
    )


class _ProbeError(Exception):
    def __init__(self, error_key: str, placeholders: dict[str, str] | None = None) -> None:
        super().__init__(error_key)
        self.error_key = error_key
        self.placeholders = placeholders or {}


async def _probe_device(host: str, port: int) -> dict[str, Any]:
    """Connect to the device, validate firmware, return its metadata."""
    client = MarstekClient(host=host, port=port)
    try:
        await client.connect()
    except MarstekError as exc:
        _LOGGER.debug("Probe: cannot connect to %s:%s — %s", host, port, exc)
        raise _ProbeError("cannot_connect") from exc

    try:
        try:
            meta = await client.get_device()
        except MarstekApiError as exc:
            _LOGGER.debug("Probe: device error: %s", exc)
            raise _ProbeError("invalid_response") from exc
        except MarstekError as exc:
            _LOGGER.debug("Probe: transport error: %s", exc)
            raise _ProbeError("cannot_connect") from exc

        firmware = int(meta.get("ver", 0))
        if firmware < MIN_FIRMWARE_VERSION:
            raise _ProbeError(
                "firmware_too_old",
                {"firmware": str(firmware), "minimum": str(MIN_FIRMWARE_VERSION)},
            )

        # Sanity: also try Bat.GetStatus to confirm the Open API is fully enabled.
        try:
            await client.bat_get_status()
        except MarstekError as exc:
            _LOGGER.debug("Probe: Bat.GetStatus failed: %s", exc)
            raise _ProbeError("invalid_response") from exc

        return meta
    finally:
        await client.aclose()
