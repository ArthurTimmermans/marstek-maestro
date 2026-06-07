#!/usr/bin/env python3
"""Standalone CLI to probe a Marstek Venus over the Open API.

No Home Assistant imports — runnable from any Python 3.11+ environment.
Useful for triaging firmware quirks, validating that the Open API feature is
enabled, or capturing raw responses to attach to bug reports.

Usage:
    python tools/marstek_probe.py discover
    python tools/marstek_probe.py call --host 192.168.x.y --method Bat.GetStatus
    python tools/marstek_probe.py call --host 192.168.x.y --method ES.SetMode \\
        --params '{"id":0, "config":{"mode":"Auto","auto_cfg":{"enable":1}}}'
    python tools/marstek_probe.py call --host 192.168.x.y --method ES.GetStatus --debug
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import logging
import socket
import sys
from typing import Any

DEFAULT_PORT = 30000
DEFAULT_TIMEOUT = 2.0
DEFAULT_RETRIES = 3
DEFAULT_BROADCAST = "255.255.255.255"

_LOGGER = logging.getLogger("marstek_probe")


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None
        self.pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.discovery: list[tuple[dict[str, Any], tuple[str, int]]] = []

    def connection_made(self, transport: asyncio.DatagramTransport) -> None:  # type: ignore[override]
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:  # type: ignore[override]
        _LOGGER.debug("recv from %s: %s", addr, data[:200])
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            _LOGGER.debug("malformed datagram: %s", exc)
            return
        # Discovery collects all
        self.discovery.append((payload, addr))
        # Regular calls resolve by id
        msg_id = payload.get("id")
        if isinstance(msg_id, int):
            fut = self.pending.pop(msg_id, None)
            if fut is not None and not fut.done():
                fut.set_result(payload)


async def _open(port: int, *, broadcast: bool) -> tuple[asyncio.DatagramTransport, _Protocol]:
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(
        _Protocol,
        local_addr=("0.0.0.0", port),
        allow_broadcast=broadcast,
        reuse_port=True,
    )
    if broadcast:
        sock: socket.socket | None = transport.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass
    return transport, protocol  # type: ignore[return-value]


async def cmd_discover(args: argparse.Namespace) -> int:
    transport, protocol = await _open(args.port, broadcast=True)
    try:
        request = json.dumps(
            {"id": 0, "method": "Marstek.GetDevice", "params": {"ble_mac": "0"}}
        ).encode("utf-8")
        transport.sendto(request, (args.broadcast, args.port))
        _LOGGER.debug("discovery broadcast sent to %s:%s", args.broadcast, args.port)
        await asyncio.sleep(args.timeout)
    finally:
        transport.close()

    if not protocol.discovery:
        print("No Marstek devices found.")
        return 1
    for payload, addr in protocol.discovery:
        result = payload.get("result") or {}
        print(
            f"- {result.get('device')} fw {result.get('ver')} "
            f"@ {result.get('ip', addr[0])} "
            f"ble_mac={result.get('ble_mac')} ssid={result.get('wifi_name')}"
        )
    return 0


async def cmd_call(args: argparse.Namespace) -> int:
    params: dict[str, Any] = {}
    if args.params:
        params = json.loads(args.params)
    elif args.method != "Marstek.GetDevice":
        params = {"id": 0}

    transport, protocol = await _open(args.port, broadcast=False)
    counter = itertools.count(1)
    msg_id = next(counter)
    request = {"id": msg_id, "method": args.method, "params": params}
    payload = json.dumps(request).encode("utf-8")

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[dict[str, Any]] = loop.create_future()
    protocol.pending[msg_id] = fut

    try:
        for attempt in range(args.retries):
            _LOGGER.debug("send to %s:%s: %s", args.host, args.port, request)
            transport.sendto(payload, (args.host, args.port))
            try:
                response = await asyncio.wait_for(fut, timeout=args.timeout)
                break
            except asyncio.TimeoutError:
                if attempt + 1 >= args.retries:
                    print(f"Timeout after {args.retries} attempts", file=sys.stderr)
                    return 2
                _LOGGER.debug("timeout on attempt %d, retrying", attempt + 1)
                # Reset future for next attempt
                fut = loop.create_future()
                protocol.pending[msg_id] = fut
        else:  # pragma: no cover
            return 2
    finally:
        transport.close()

    print(json.dumps(response, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--debug", action="store_true", help="Enable DEBUG logging.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="UDP port (default 30000).")
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="Per-attempt timeout in seconds."
    )
    parser.add_argument(
        "--retries", type=int, default=DEFAULT_RETRIES, help="Number of attempts for `call`."
    )

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_disc = sub.add_parser("discover", help="UDP-broadcast Marstek.GetDevice on the LAN.")
    p_disc.add_argument("--broadcast", default=DEFAULT_BROADCAST, help="Broadcast address.")
    p_disc.set_defaults(func=cmd_discover)

    p_call = sub.add_parser("call", help="Send any Open-API method to a known device.")
    p_call.add_argument("--host", required=True, help="Device IP.")
    p_call.add_argument("--method", required=True, help="Open-API method name.")
    p_call.add_argument("--params", help="JSON params object (optional).")
    p_call.set_defaults(func=cmd_call)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    return asyncio.run(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
