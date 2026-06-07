"""Shared fixtures: the mock UDP "battery" the api/coordinator tests speak to."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import pytest


@dataclass(slots=True)
class MockRequest:
    """One request received by the mock battery."""

    payload: dict[str, Any]
    addr: tuple[str, int]


@dataclass(slots=True)
class MockBatteryConfig:
    """Mutable per-test config for the mock battery.

    Set fields between requests to script different behaviours:
      - drop_next: drop the next N requests without responding (counts down).
      - error_for_methods: methods that should return an error envelope.
      - responses: per-method full result payload override.
      - response_delay_s: artificial delay before responding.
      - quirky_units: if True, return small rated_capacity/bat_cap (kWh-as-Wh).
      - wifi_response / ble_response: stock slow-tier replies.
    """

    drop_next: int = 0
    error_for_methods: dict[str, dict[str, Any]] = field(default_factory=dict)
    responses: dict[str, dict[str, Any]] = field(default_factory=dict)
    response_delay_s: float = 0.0
    quirky_units: bool = False


class _MockBattery(asyncio.DatagramProtocol):
    """The protocol that pretends to be a Marstek Venus on the loopback interface."""

    def __init__(self, config: MockBatteryConfig, requests_log: list[MockRequest]) -> None:
        self.config = config
        self.transport: asyncio.DatagramTransport | None = None
        self.requests = requests_log

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:  # type: ignore[override]
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:  # type: ignore[override]
        try:
            req = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        self.requests.append(MockRequest(payload=req, addr=addr))

        if self.config.drop_next > 0:
            self.config.drop_next -= 1
            return

        method = req.get("method")
        req_id = req.get("id")

        if method in self.config.error_for_methods:
            err = self.config.error_for_methods[method]
            reply = {
                "id": req_id,
                "src": "VenusE-mock",
                "error": err,
            }
        else:
            result = self._result_for(method, req)
            result.setdefault("id", req_id if isinstance(req_id, int) else 0)
            reply = {"id": req_id, "src": "VenusE-mock", "result": result}

        payload = json.dumps(reply).encode("utf-8")
        if self.transport is None:  # pragma: no cover - defensive
            return

        if self.config.response_delay_s > 0:
            loop = asyncio.get_running_loop()
            loop.call_later(self.config.response_delay_s, self.transport.sendto, payload, addr)
        else:
            self.transport.sendto(payload, addr)

    # -- canned responses --

    def _result_for(self, method: str, req: dict[str, Any]) -> dict[str, Any]:
        if method in self.config.responses:
            return dict(self.config.responses[method])
        if method == "Marstek.GetDevice":
            return {
                "device": "VenusE",
                "ver": 148,
                "ble_mac": "0011223344aa",
                "wifi_mac": "aabbccddee01",
                "wifi_name": "MockNet",
                "ip": "127.0.0.1",
            }
        if method == "Wifi.GetStatus":
            return {
                "wifi_mac": "aabbccddee01",
                "ssid": "MockNet",
                "rssi": -55,
                "sta_ip": "127.0.0.1",
                "sta_gate": "127.0.0.1",
                "sta_mask": "255.255.255.0",
                "sta_dns": "127.0.0.1",
            }
        if method == "BLE.GetStatus":
            return {"state": "connect", "ble_mac": "0011223344aa"}
        if method == "Bat.GetStatus":
            if self.config.quirky_units:
                return {
                    "soc": 80,
                    "charg_flag": True,
                    "dischrg_flag": True,
                    "bat_temp": 22.0,
                    "bat_capacity": 4.0,    # kWh-as-Wh
                    "rated_capacity": 5.12,  # kWh-as-Wh
                }
            return {
                "soc": 80,
                "charg_flag": True,
                "dischrg_flag": True,
                "bat_temp": 22.0,
                "bat_capacity": 4096.0,
                "rated_capacity": 5120.0,
            }
        if method == "ES.GetStatus":
            return {
                "bat_soc": 80,
                "bat_cap": 5120,
                "pv_power": 0,
                "ongrid_power": 0,
                "offgrid_power": 0,
                "bat_power": 0,
                "total_pv_energy": 0,
                "total_grid_output_energy": 0,
                "total_grid_input_energy": 0,
                "total_load_energy": 0,
            }
        if method == "ES.GetMode":
            return {
                "mode": "Auto",
                "ongrid_power": 0,
                "offgrid_power": 0,
                "bat_soc": 80,
                "ct_state": 0,
                "a_power": 0,
                "b_power": 0,
                "c_power": 0,
                "total_power": 0,
                "input_energy": 0,
                "output_energy": 0,
            }
        if method == "ES.SetMode":
            return {"set_result": True}
        if method in {"DOD.SET", "Ble.Adv", "Led.Ctrl"}:
            return {"set_result": True}
        if method == "EM.GetStatus":
            return {
                "ct_state": 0,
                "a_power": 0,
                "b_power": 0,
                "c_power": 0,
                "total_power": 0,
                "input_energy": 0,
                "output_energy": 0,
            }
        if method == "PV.GetStatus":
            return {"pv1_power": 0, "pv1_voltage": 0, "pv1_current": 0, "pv1_state": 0}
        return {}


@dataclass(slots=True)
class MockBatteryHandle:
    """What the test fixture returns to the test function."""

    host: str
    port: int
    config: MockBatteryConfig
    requests: list[MockRequest]
    transport: asyncio.DatagramTransport
    protocol: _MockBattery

    async def aclose(self) -> None:
        self.transport.close()


def _free_port() -> int:
    """Allocate a free UDP port on localhost."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])
    finally:
        s.close()


@pytest.fixture
async def mock_battery() -> AsyncIterator[MockBatteryHandle]:
    """Spin up a mock Marstek battery on a free local port."""
    port = _free_port()
    config = MockBatteryConfig()
    requests_log: list[MockRequest] = []
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(
        lambda: _MockBattery(config, requests_log),
        local_addr=("127.0.0.1", port),
        allow_broadcast=True,
        reuse_port=True,
    )
    handle = MockBatteryHandle(
        host="127.0.0.1",
        port=port,
        config=config,
        requests=requests_log,
        transport=transport,
        protocol=protocol,  # type: ignore[arg-type]
    )
    try:
        yield handle
    finally:
        await handle.aclose()


@pytest.fixture
def free_port() -> Callable[[], int]:
    return _free_port
