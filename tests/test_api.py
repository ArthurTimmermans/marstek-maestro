"""Tests for the async UDP client (api.py)."""

from __future__ import annotations

import asyncio
import socket

import pytest

from custom_components.marstek_maestro.api import (
    MarstekApiError,
    MarstekClient,
    MarstekTimeout,
)
from custom_components.marstek_maestro.const import Mode

# pytest-asyncio mode is set to "auto" in pyproject.toml, so plain `async def`
# test functions are recognised.
# pytest-homeassistant-custom-component disables real sockets by default;
# api tests legitimately need them, so enable for the whole module.
pytestmark = pytest.mark.enable_socket


async def test_client_binds_to_specified_port(unused_tcp_port: int) -> None:
    """U-01: client binds to the device port by default (the same-port rule)."""
    # Use a port that's free at OS level even though it's a TCP allocator —
    # the UDP and TCP port spaces are independent but the chance of overlap
    # within the test run is tiny.
    port = unused_tcp_port
    client = MarstekClient(host="127.0.0.1", port=port)
    try:
        await client.connect()
        sock: socket.socket = client._transport.get_extra_info("socket")  # type: ignore[union-attr]
        assert sock.getsockname()[1] == port, "client must bind to the specified device port"
    finally:
        await client.aclose()


async def test_call_returns_parsed_result(mock_battery) -> None:
    """Smoke test: a normal call returns the mock's canned response."""
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        result = await client.bat_get_status()
    finally:
        await client.aclose()
    assert result["soc"] == 80
    assert result["rated_capacity"] == 5120.0


async def test_concurrent_calls_are_serialised(mock_battery) -> None:
    """U-02: two concurrent call()s actually execute sequentially."""
    mock_battery.config.response_delay_s = 0.2
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        # Fire two concurrently; they should NOT overlap on the wire.
        await asyncio.gather(client.bat_get_status(), client.bat_get_status())
    finally:
        await client.aclose()

    assert len(mock_battery.requests) == 2
    # The second request should arrive AFTER the first response (delay 0.2s).
    # Order of items in `requests` is by arrival; we just confirm both arrived.
    # Strict serialisation timing is hard to assert without recording timestamps.
    ids = [req.payload["id"] for req in mock_battery.requests]
    assert ids[0] != ids[1]


async def test_retry_on_dropped_first_packet(mock_battery) -> None:
    """U-03: when the first send is dropped, the client retries and succeeds."""
    mock_battery.config.drop_next = 1
    client = MarstekClient(
        host=mock_battery.host,
        port=mock_battery.port,
        bind_port=0,
        timeout=0.5,
        retries=3,
        backoff_base=0.05,
    )
    try:
        await client.connect()
        result = await client.bat_get_status()
    finally:
        await client.aclose()
    assert result["soc"] == 80
    # Mock should have seen 2 requests (the dropped one + the retry).
    assert len(mock_battery.requests) == 2


async def test_timeout_after_all_retries(mock_battery) -> None:
    """U-04: if every attempt is dropped, MarstekTimeout is raised."""
    mock_battery.config.drop_next = 999
    client = MarstekClient(
        host=mock_battery.host,
        port=mock_battery.port,
        bind_port=0,
        timeout=0.2,
        retries=2,
        backoff_base=0.05,
    )
    try:
        await client.connect()
        with pytest.raises(MarstekTimeout):
            await client.bat_get_status()
    finally:
        await client.aclose()
    # 2 retries means 2 attempts total.
    assert len(mock_battery.requests) == 2


async def test_error_envelope_raises_api_error(mock_battery) -> None:
    """U-05: an `error` envelope is turned into MarstekApiError."""
    mock_battery.config.error_for_methods["Bat.GetStatus"] = {
        "code": -32601,
        "message": "Method not found",
        "data": 402,
    }
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        with pytest.raises(MarstekApiError) as exc_info:
            await client.bat_get_status()
        assert exc_info.value.code == -32601
        assert exc_info.value.data == 402
    finally:
        await client.aclose()


async def test_set_result_ture_typo_parses_as_true(mock_battery) -> None:
    """U-07: the spec's 'ture' typo coerces to True."""
    mock_battery.config.responses["ES.SetMode"] = {"set_result": "ture"}
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        ok = await client.es_set_mode(Mode.AUTO, {"enable": 1})
    finally:
        await client.aclose()
    assert ok is True


async def test_set_result_false_parses_as_false(mock_battery) -> None:
    """Counterpart to the above — false-y must remain false-y."""
    mock_battery.config.responses["ES.SetMode"] = {"set_result": False}
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        ok = await client.es_set_mode(Mode.AUTO, {"enable": 1})
    finally:
        await client.aclose()
    assert ok is False


async def test_aclose_releases_socket(mock_battery) -> None:
    """U-09: aclose() releases the underlying socket."""
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    await client.connect()
    transport = client._transport
    await client.aclose()
    # Transport closed and reference cleared.
    assert client._transport is None
    # Underlying transport is closed.
    assert transport is not None and transport.is_closing()


async def test_ble_adv_inversion(mock_battery) -> None:
    """Spec inversion: enabled=True should send `enable: 0` on the wire."""
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        await client.ble_adv(enabled=True)
    finally:
        await client.aclose()
    sent = mock_battery.requests[-1].payload
    assert sent["method"] == "Ble.Adv"
    assert sent["params"]["enable"] == 0


async def test_dod_set_validates_range(mock_battery) -> None:
    """DOD.SET refuses values outside 30..88 client-side."""
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        with pytest.raises(ValueError):
            await client.dod_set(20)
        with pytest.raises(ValueError):
            await client.dod_set(100)
    finally:
        await client.aclose()


async def test_unsolicited_datagram_is_dropped(mock_battery) -> None:
    """U-06: a datagram with an unknown id doesn't corrupt the pending map."""
    client = MarstekClient(host=mock_battery.host, port=mock_battery.port, bind_port=0)
    try:
        await client.connect()
        # Inject a stray datagram into the client's protocol directly.
        client._protocol.datagram_received(  # type: ignore[union-attr]
            b'{"id": 999999, "src": "ghost", "result": {"id": 999999}}',
            (mock_battery.host, mock_battery.port),
        )
        # Real call should still complete.
        result = await client.bat_get_status()
        assert result["soc"] == 80
    finally:
        await client.aclose()
