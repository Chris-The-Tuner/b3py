"""Asynchronous Quake 3 RCON client (UDP)."""
from __future__ import annotations

import asyncio
import logging
import time

log = logging.getLogger("b3.rcon")

HEADER = b"\xff\xff\xff\xff"
PRINT = HEADER + b"print\n"


class _Proto(asyncio.DatagramProtocol):
    def __init__(self):
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.queue.put_nowait(data)

    def error_received(self, exc):
        log.warning("RCON socket error: %s", exc)


class Rcon:
    """Sends commands one after another (lock) with a minimum gap.

    ioquake3 rate-limits RCON packets per address, hence ``delay`` between commands.
    Replies can span several UDP packets: they are collected until nothing
    arrives for ``gap`` seconds.
    """

    def __init__(self, host: str, port: int, password: str, *, encoding: str = "latin-1",
                 delay: float = 0.12, timeout: float = 1.5, gap: float = 0.15):
        self.host = host
        self.port = port
        self.password = password
        self.encoding = encoding
        self.delay = delay
        self.timeout = timeout
        self.gap = gap
        self._proto: _Proto | None = None
        self._lock = asyncio.Lock()
        self._last_send = 0.0

    async def connect(self):
        loop = asyncio.get_running_loop()
        _, proto = await loop.create_datagram_endpoint(
            _Proto, remote_addr=(self.host, self.port)
        )
        self._proto = proto
        log.info("RCON target %s:%s", self.host, self.port)

    def close(self):
        if self._proto and self._proto.transport:
            self._proto.transport.close()

    async def send(self, command: str, *, timeout: float | None = None,
                   want_reply: bool = True) -> str:
        if self._proto is None:
            await self.connect()
        assert self._proto is not None
        async with self._lock:
            # drop old, late replies
            while not self._proto.queue.empty():
                self._proto.queue.get_nowait()
            wait = self.delay - (time.monotonic() - self._last_send)
            if wait > 0:
                await asyncio.sleep(wait)
            packet = HEADER + f"rcon \"{self.password}\" {command}\n".encode(self.encoding, "replace")
            self._proto.transport.sendto(packet)
            self._last_send = time.monotonic()
            log.debug("RCON > %s", command)
            if not want_reply:
                return ""
            return await self._collect(timeout or self.timeout)

    async def _collect(self, timeout: float) -> str:
        assert self._proto is not None
        chunks: list[bytes] = []
        try:
            first = await asyncio.wait_for(self._proto.queue.get(), timeout)
            chunks.append(first)
            while True:
                nxt = await asyncio.wait_for(self._proto.queue.get(), self.gap)
                chunks.append(nxt)
        except asyncio.TimeoutError:
            pass
        out = []
        for c in chunks:
            if c.startswith(PRINT):
                c = c[len(PRINT):]
            elif c.startswith(HEADER):
                c = c[len(HEADER):]
            out.append(c.decode(self.encoding, "replace"))
        text = "".join(out)
        if text.startswith("Bad rconpassword"):
            log.error("Wrong RCON password!")
        elif text.startswith("No rconpassword set"):
            log.error("No rconpassword set on the server!")
        log.debug("RCON < %r", text[:300])
        return text
