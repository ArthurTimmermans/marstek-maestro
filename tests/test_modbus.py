"""Tests for the Modbus decode logic and control mappings (pure, no network)."""

from __future__ import annotations

import pytest

from custom_components.marstek_maestro.const import (
    FORCE_MODE_FROM_REG,
    FORCE_MODE_TO_REG,
    MODBUS_READ_REGISTERS,
    RS485_CONTROL_DISABLE,
    RS485_CONTROL_ENABLE,
    WORK_MODE_FROM_REG,
    WORK_MODE_TO_REG,
    ForceMode,
    WorkMode,
)
from custom_components.marstek_maestro.modbus_client import _decode


def test_decode_u16() -> None:
    assert _decode([918], "u16", 0.1) == pytest.approx(91.8)


def test_decode_i16_negative() -> None:
    # 64704 as int16 = -832
    assert _decode([64704], "i16", 1.0) == pytest.approx(-832.0)


def test_decode_i16_current_scale() -> None:
    # 65377 as int16 = -159, * 0.1 = -15.9 A
    assert _decode([65377], "i16", 0.1) == pytest.approx(-15.9)


def test_decode_u32() -> None:
    # [0, 1653] = 1653, * 0.01 = 16.53 kWh
    assert _decode([0, 1653], "u32", 0.01) == pytest.approx(16.53)


def test_decode_i32_negative() -> None:
    # high word 0xFFFF, low 0xFFFF -> -1
    assert _decode([0xFFFF, 0xFFFF], "i32", 1.0) == pytest.approx(-1.0)


def test_decode_rssi_negation() -> None:
    # wifi rssi stored positive, scale -1 -> negative dBm
    assert _decode([44], "i16", -1.0) == pytest.approx(-44.0)


def test_work_mode_roundtrip() -> None:
    for mode in WorkMode:
        assert WORK_MODE_FROM_REG[WORK_MODE_TO_REG[mode]] == mode
    assert WORK_MODE_TO_REG[WorkMode.ANTI_FEED] == 1  # self-consumption


def test_force_mode_roundtrip() -> None:
    for mode in ForceMode:
        assert FORCE_MODE_FROM_REG[FORCE_MODE_TO_REG[mode]] == mode
    assert FORCE_MODE_TO_REG[ForceMode.STANDBY] == 0
    assert FORCE_MODE_TO_REG[ForceMode.CHARGE] == 1
    assert FORCE_MODE_TO_REG[ForceMode.DISCHARGE] == 2


def test_rs485_control_magic_values() -> None:
    assert RS485_CONTROL_ENABLE == 21930
    assert RS485_CONTROL_DISABLE == 21947
    assert RS485_CONTROL_ENABLE != RS485_CONTROL_DISABLE


def test_register_map_shapes() -> None:
    # Every entry is (address, count, dtype, scale); u32/i32 use 2 registers.
    for key, (addr, count, dtype, scale) in MODBUS_READ_REGISTERS.items():
        assert isinstance(addr, int)
        assert dtype in ("u16", "i16", "u32", "i32")
        if dtype in ("u32", "i32"):
            assert count == 2, f"{key} is 32-bit but count={count}"
        else:
            assert count == 1
