"""Async UDP client for the Marstek Open API.

Carry-over rules from the protocol notes (see docs/protocol.md §1.1):

  1. Source port must equal destination port. The OS socket is bound to the
     device's port so replies arrive on the same socket they were sent from.
  2. One in-flight request at a time per device, serialised by an asyncio.Lock.
  3. Retry with exponential back-off on timeout — the device drops packets.

Why: those three constraints are what make this work reliably over Wi-Fi.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import socket
from dataclasses import dataclass
from typing import Any

from .const import (
    DEFAULT_BROADCAST,
    DEFAULT_PORT,
    DISCOVERY_TIMEOUT_S,
    REQUEST_RETRIES,
    REQUEST_TIMEOUT_S,
    RETRY_BACKOFF_BASE_S,
    Mode,
)

_LOGGER = logging.getLogger(__name__)


# --- Exceptions ---------------------------------------------------------------


class MarstekError(Exception):
    """Base exception for Marstek API failures."""


class MarstekTimeout(MarstekError):
    """Raised when a request times out after all retries."""


class MarstekApiError(MarstekError):
    """Raised when the device returns an `error` envelope."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.data = data


# --- Discovery payload --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DiscoveredDevice:
    """One entry from a `Marstek.GetDevice` broadcast reply."""

    device: str
    firmware: int
    ble_mac: str
    wifi_mac: str
    wifi_name: str | None
    ip: str
    src_addr: tuple[str, int]


# --- Protocol -----------------------------------------------------------------


class _MarstekProtocol(asyncio.DatagramProtocol):
    """asyncio.DatagramProtocol that resolves response futures by `id`.

    Single-device variant. `pending` is keyed by JSON-RPC `id`. Unsolicited
    or id-mismatched datagrams are logged at DEBUG and dropped.
    """

    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None
        self.pending: dict[int, asyncio.Future[dict[str, Any]]] = {}

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:  # type: ignore[override]
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:  # type: ignore[override]
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _LOGGER.debug("Dropping malformed datagram from %s: %s", addr, exc)
            return
        msg_id = payload.get("id")
        if not isinstance(msg_id, int):
            _LOGGER.debug("Dropping datagram without integer id from %s: %r", addr, payload)
            return
        fut = self.pending.pop(msg_id, None)
        if fut is None or fut.done():
            _LOGGER.debug("Dropping unsolicited / late datagram id=%s from %s", msg_id, addr)
            return
        fut.set_result(payload)

    def connection_lost(self, exc: Exception | None) -> None:  # type: ignore[override]
        for fut in self.pending.values():
            if not fut.done():
                fut.set_exception(MarstekError(f"UDP transport lost: {exc}"))
        self.pending.clear()


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    """DatagramProtocol that collects all replies into a list until closed."""

    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None
        self.replies: list[tuple[dict[str, Any], tuple[str, int]]] = []

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:  # type: ignore[override]
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:  # type: ignore[override]
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _LOGGER.debug("Dropping malformed discovery datagram from %s: %s", addr, exc)
            return
        self.replies.append((payload, addr))


# --- Client -------------------------------------------------------------------


class MarstekClient:
    """Async UDP client for a single Marstek device."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        timeout: float = REQUEST_TIMEOUT_S,
        retries: int = REQUEST_RETRIES,
        backoff_base: float = RETRY_BACKOFF_BASE_S,
        bind_port: int | None = None,
    ) -> None:
        self.host = host
        self.port = port
        # In production we always bind to `port` so the device's same-port rule
        # is honoured. Tests may pass bind_port=0 to use an ephemeral port and
        # avoid colliding with a mock-battery socket on the same machine.
        self.bind_port = port if bind_port is None else bind_port
        self.timeout = timeout
        self.retries = retries
        self.backoff_base = backoff_base

        self._lock = asyncio.Lock()
        self._id_iter = itertools.count(1)
        self._transport: asyncio.DatagramTransport | None = None
        self._protocol: _MarstekProtocol | None = None

    # -- lifecycle --

    async def connect(self) -> None:
        """Bind the UDP socket and start the protocol."""
        if self._transport is not None:
            return
        loop = asyncio.get_running_loop()
        try:
            transport, protocol = await loop.create_datagram_endpoint(
                _MarstekProtocol,
                local_addr=("0.0.0.0", self.bind_port),
                allow_broadcast=True,
                reuse_port=True,
            )
        except OSError as exc:
            raise MarstekError(
                f"Cannot bind UDP socket on port {self.bind_port}: {exc}. "
                "Another process may already own the port."
            ) from exc
        self._transport = transport
        self._protocol = protocol  # type: ignore[assignment]

    async def aclose(self) -> None:
        """Close the socket and cancel pending futures."""
        if self._transport is not None:
            self._transport.close()
            self._transport = None
        if self._protocol is not None:
            for fut in self._protocol.pending.values():
                if not fut.done():
                    fut.cancel()
            self._protocol.pending.clear()
            self._protocol = None

    # -- core call --

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send a JSON-RPC request and return the parsed `result` dict.

        Serialised on `self._lock`. Retries on timeout with exponential
        back-off. Raises MarstekTimeout on exhaustion, MarstekApiError on a
        device-side `error` envelope.
        """
        if self._transport is None or self._protocol is None:
            raise MarstekError("Client is not connected; call connect() first.")

        async with self._lock:
            last_exc: Exception | None = None
            for attempt in range(self.retries):
                msg_id = next(self._id_iter)
                request = {"id": msg_id, "method": method, "params": params or {}}
                payload = json.dumps(request).encode("utf-8")

                loop = asyncio.get_running_loop()
                fut: asyncio.Future[dict[str, Any]] = loop.create_future()
                self._protocol.pending[msg_id] = fut

                try:
                    self._transport.sendto(payload, (self.host, self.port))
                except OSError as exc:
                    self._protocol.pending.pop(msg_id, None)
                    raise MarstekError(f"sendto failed: {exc}") from exc

                try:
                    response = await asyncio.wait_for(fut, timeout=self.timeout)
                except asyncio.TimeoutError as exc:
                    self._protocol.pending.pop(msg_id, None)
                    last_exc = exc
                    # Back off and retry.
                    if attempt + 1 < self.retries:
                        await asyncio.sleep(self.backoff_base * (2**attempt))
                    continue
                except asyncio.CancelledError:
                    self._protocol.pending.pop(msg_id, None)
                    raise

                if "error" in response:
                    err = response["error"]
                    raise MarstekApiError(
                        int(err.get("code", -1)),
                        str(err.get("message", "")),
                        err.get("data"),
                    )

                result = response.get("result")
                if not isinstance(result, dict):
                    raise MarstekError(
                        f"Device response missing 'result' object: {response!r}"
                    )
                return result

            raise MarstekTimeout(
                f"{method} timed out after {self.retries} attempts: {last_exc}"
            )

    # -- typed helpers ---------------------------------------------------------
    # One per documented method. They wrap call() and normalise the few quirks
    # that are universal (Ble.Adv enable inversion, "ture" → True).

    async def get_device(self) -> dict[str, Any]:
        return await self.call("Marstek.GetDevice", {"ble_mac": "0"})

    async def wifi_get_status(self, *, instance_id: int = 0) -> dict[str, Any]:
        return await self.call("Wifi.GetStatus", {"id": instance_id})

    async def ble_get_status(self, *, instance_id: int = 0) -> dict[str, Any]:
        return await self.call("BLE.GetStatus", {"id": instance_id})

    async def bat_get_status(self, *, instance_id: int = 0) -> dict[str, Any]:
        return await self.call("Bat.GetStatus", {"id": instance_id})

    async def pv_get_status(self, *, instance_id: int = 0) -> dict[str, Any]:
        return await self.call("PV.GetStatus", {"id": instance_id})

    async def es_get_status(self, *, instance_id: int = 0) -> dict[str, Any]:
        return await self.call("ES.GetStatus", {"id": instance_id})

    async def es_get_mode(self, *, instance_id: int = 0) -> dict[str, Any]:
        return await self.call("ES.GetMode", {"id": instance_id})

    async def es_set_mode(
        self, mode: Mode, mode_cfg: dict[str, Any], *, instance_id: int = 0
    ) -> bool:
        """Set the device's operating mode.

        `mode_cfg` is the per-mode config object (e.g. {"power": 500, "cd_time": 60}
        for Passive). Returns True on success.
        """
        cfg_key = _MODE_CFG_KEYS[mode]
        params = {"id": instance_id, "config": {"mode": mode.value, cfg_key: mode_cfg}}
        result = await self.call("ES.SetMode", params)
        return _parse_set_result(result)

    async def em_get_status(self, *, instance_id: int = 0) -> dict[str, Any]:
        return await self.call("EM.GetStatus", {"id": instance_id})

    async def dod_set(self, value: int, *, instance_id: int = 0) -> bool:
        if not 30 <= value <= 88:
            raise ValueError(f"DOD value must be 30..88, got {value}")
        # Spec example uses lowercase 'value'; method spelling per spec is "DOD.SET".
        result = await self.call("DOD.SET", {"id": instance_id, "value": value})
        return _parse_set_result(result)

    async def ble_adv(self, *, enabled: bool, instance_id: int = 0) -> bool:
        """Toggle BLE advertising.

        Spec inversion: device wants `enable=0` to TURN ON advertising and
        `enable=1` to TURN OFF. We invert here so callers can use a natural
        boolean.
        """
        device_value = 0 if enabled else 1
        result = await self.call("Ble.Adv", {"id": instance_id, "enable": device_value})
        return _parse_set_result(result)

    async def led_ctrl(self, *, on: bool, instance_id: int = 0) -> bool:
        result = await self.call("Led.Ctrl", {"id": instance_id, "state": 1 if on else 0})
        return _parse_set_result(result)

    # -- discovery (classmethod) ----------------------------------------------

    @classmethod
    async def discover(
        cls,
        *,
        port: int = DEFAULT_PORT,
        broadcast: str = DEFAULT_BROADCAST,
        timeout: float = DISCOVERY_TIMEOUT_S,
    ) -> list[DiscoveredDevice]:
        """Broadcast Marstek.GetDevice and collect replies for `timeout` seconds."""
        loop = asyncio.get_running_loop()
        # We bind to the device port so replies route back to us (same-port rule).
        try:
            transport, protocol = await loop.create_datagram_endpoint(
                _DiscoveryProtocol,
                local_addr=("0.0.0.0", port),
                allow_broadcast=True,
                reuse_port=True,
            )
        except OSError as exc:
            raise MarstekError(f"Cannot bind discovery socket on port {port}: {exc}") from exc

        # Enable SO_BROADCAST explicitly; allow_broadcast above should already do this on
        # most platforms, but on some macOS builds it does not.
        sock: socket.socket | None = transport.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:  # pragma: no cover - best-effort
                pass

        try:
            request = json.dumps(
                {"id": 0, "method": "Marstek.GetDevice", "params": {"ble_mac": "0"}}
            ).encode("utf-8")
            try:
                transport.sendto(request, (broadcast, port))
            except OSError as exc:
                raise MarstekError(f"Discovery sendto failed: {exc}") from exc
            await asyncio.sleep(timeout)
            return [_parse_discovery_reply(p, a) for p, a in protocol.replies]
        finally:
            transport.close()


# --- helpers ------------------------------------------------------------------


_MODE_CFG_KEYS: dict[Mode, str] = {
    Mode.AUTO: "auto_cfg",
    Mode.AI: "ai_cfg",
    Mode.MANUAL: "manual_cfg",
    Mode.PASSIVE: "passive_cfg",
    Mode.UPS: "ups_cfg",
}


def _parse_set_result(result: dict[str, Any]) -> bool:
    """Coerce the device's `set_result` field to a bool.

    Some spec examples spell `true` as the typo `"ture"`. Real devices return
    a proper boolean; this is defensive normalisation.
    """
    raw = result.get("set_result")
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.lower() in {"true", "ture", "1"}
    if isinstance(raw, (int, float)):
        return bool(raw)
    raise MarstekError(f"Cannot parse set_result: {raw!r}")


def _parse_discovery_reply(payload: dict[str, Any], src: tuple[str, int]) -> DiscoveredDevice:
    """Build a DiscoveredDevice from a Marstek.GetDevice reply."""
    result = payload.get("result", {}) or {}
    return DiscoveredDevice(
        device=str(result.get("device", "")),
        firmware=int(result.get("ver", 0)),
        ble_mac=str(result.get("ble_mac", "")),
        wifi_mac=str(result.get("wifi_mac", "")),
        wifi_name=result.get("wifi_name"),
        ip=str(result.get("ip", src[0])),
        src_addr=src,
    )
