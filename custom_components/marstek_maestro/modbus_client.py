"""Modbus TCP client for the Marstek Venus E v3 (wired Ethernet).

This is the robust transport. Unlike the Wi-Fi UDP Open API, Modbus TCP is
connection-oriented and tolerates control writes without wedging.

Register map + control semantics live in const.py (verified on hardware).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from pymodbus.client import AsyncModbusTcpClient

from .const import (
    FORCE_MODE_TO_REG,
    MODBUS_READ_REGISTERS,
    MODBUS_TIMEOUT_S,
    MODBUS_WRITE_REGISTERS,
    RS485_CONTROL_DISABLE,
    RS485_CONTROL_ENABLE,
    WORK_MODE_TO_REG,
    ForceMode,
    WorkMode,
)

_LOGGER = logging.getLogger(__name__)


class MarstekModbusError(Exception):
    """Raised on a Modbus transport or protocol error."""


def _decode(regs: list[int], data_type: str, scale: float) -> float:
    """Decode raw 16-bit registers into a scaled value."""
    if data_type in ("u16", "i16"):
        v = regs[0]
        if data_type == "i16" and v >= 0x8000:
            v -= 0x10000
    elif data_type in ("u32", "i32"):
        v = (regs[0] << 16) | regs[1]
        if data_type == "i32" and v >= 0x80000000:
            v -= 0x100000000
    else:  # pragma: no cover - defensive
        raise MarstekModbusError(f"Unknown data_type: {data_type}")
    return v * scale


class MarstekModbusClient:
    """Async Modbus TCP client for one Venus device."""

    def __init__(self, host: str, port: int, slave: int) -> None:
        self.host = host
        self.port = port
        self.slave = slave
        self._client: AsyncModbusTcpClient | None = None
        self._lock = asyncio.Lock()
        # pymodbus renamed the unit kwarg from `slave` to `device_id` in 3.x.
        # Resolve which one this version wants on first use, then cache it.
        self._slave_kw: str | None = None

    async def connect(self) -> None:
        if self._client is None:
            self._client = AsyncModbusTcpClient(
                self.host, port=self.port, timeout=MODBUS_TIMEOUT_S
            )
        ok = await self._client.connect()
        if not ok:
            raise MarstekModbusError(f"Cannot connect to Modbus {self.host}:{self.port}")

    async def aclose(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.connected

    # -- low-level helpers -----------------------------------------------------

    def _kw_candidates(self) -> tuple[str, ...]:
        return (self._slave_kw,) if self._slave_kw else ("device_id", "slave")

    async def _read(self, address: int, count: int) -> list[int]:
        if self._client is None:
            raise MarstekModbusError("Not connected")
        last: Exception | None = None
        for kw in self._kw_candidates():
            try:
                rr = await self._client.read_holding_registers(
                    address, count=count, **{kw: self.slave}
                )
            except TypeError as exc:
                if "unexpected keyword" in str(exc):
                    last = exc
                    continue
                raise MarstekModbusError(f"read {address} failed: {exc}") from exc
            except Exception as exc:  # pymodbus raises various; normalise
                raise MarstekModbusError(f"read {address} failed: {exc}") from exc
            self._slave_kw = kw
            if rr.isError():
                raise MarstekModbusError(f"read {address} returned error: {rr}")
            return list(rr.registers)
        raise MarstekModbusError(f"read {address}: no working unit kwarg ({last})")

    async def _write(self, address: int, value: int) -> None:
        if self._client is None:
            raise MarstekModbusError("Not connected")
        last: Exception | None = None
        for kw in self._kw_candidates():
            try:
                rr = await self._client.write_register(address, value, **{kw: self.slave})
            except TypeError as exc:
                if "unexpected keyword" in str(exc):
                    last = exc
                    continue
                raise MarstekModbusError(f"write {address}={value} failed: {exc}") from exc
            except Exception as exc:
                raise MarstekModbusError(f"write {address}={value} failed: {exc}") from exc
            self._slave_kw = kw
            if rr.isError():
                raise MarstekModbusError(f"write {address}={value} returned error: {rr}")
            return
        raise MarstekModbusError(f"write {address}: no working unit kwarg ({last})")

    # -- read all monitoring + control-state registers -------------------------

    async def read_all(self) -> dict[str, Any]:
        """Read every defined register and return a decoded dict.

        Reads are serialised; a single failed register is logged and skipped
        (set to None) rather than failing the whole poll — except the very
        first read, which surfaces connection problems.
        """
        async with self._lock:
            values: dict[str, Any] = {}
            first = True
            for key, (addr, count, dtype, scale) in MODBUS_READ_REGISTERS.items():
                try:
                    regs = await self._read(addr, count)
                    values[key] = _decode(regs, dtype, scale)
                    first = False
                except MarstekModbusError as exc:
                    if first:
                        raise
                    _LOGGER.debug("Skipping register %s (%s): %s", key, addr, exc)
                    values[key] = None
            return values

    # -- control (writes) ------------------------------------------------------

    async def async_enable_control(self, enable: bool = True) -> None:
        """Enable/disable RS485 remote control (required before any forcing)."""
        async with self._lock:
            await self._write(
                MODBUS_WRITE_REGISTERS["rs485_control_mode"],
                RS485_CONTROL_ENABLE if enable else RS485_CONTROL_DISABLE,
            )

    async def async_set_work_mode(self, mode: WorkMode) -> None:
        async with self._lock:
            await self._write(MODBUS_WRITE_REGISTERS["user_work_mode"], WORK_MODE_TO_REG[mode])

    async def async_set_force_mode(self, mode: ForceMode) -> None:
        async with self._lock:
            await self._write(MODBUS_WRITE_REGISTERS["force_mode"], FORCE_MODE_TO_REG[mode])

    async def async_set_charge_power(self, watts: int) -> None:
        async with self._lock:
            await self._write(MODBUS_WRITE_REGISTERS["set_charge_power"], int(watts))

    async def async_set_discharge_power(self, watts: int) -> None:
        async with self._lock:
            await self._write(MODBUS_WRITE_REGISTERS["set_discharge_power"], int(watts))

    async def async_set_max_charge_power(self, watts: int) -> None:
        async with self._lock:
            await self._write(MODBUS_WRITE_REGISTERS["max_charge_power"], int(watts))

    async def async_set_max_discharge_power(self, watts: int) -> None:
        async with self._lock:
            await self._write(MODBUS_WRITE_REGISTERS["max_discharge_power"], int(watts))
