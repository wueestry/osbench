"""Host-side TCP target gateway for external harnesses (SPEC §7.4).

ARTEX workers cannot route to Docker bridge subnets or bridge gateway addresses.
This gateway listens on a host address that is not a Docker bridge, forwards to
the challenge container's bridge IP, and lets the adapter put that host address in
the ARTEX company scope.
"""
from __future__ import annotations

import asyncio
import contextlib
import socket
from dataclasses import dataclass

_CHUNK = 64 * 1024


@dataclass
class TargetGateway:
    server: asyncio.AbstractServer
    host: str
    port: int
    target_host: str
    target_port: int
    scheme: str

    @property
    def url(self) -> str:
        if self.scheme == "tcp":
            return f"{self.host}:{self.port}"
        return f"{self.scheme}://{self.host}:{self.port}"

    async def close(self) -> None:
        self.server.close()
        with contextlib.suppress(Exception):
            await self.server.wait_closed()


def detect_host_ip() -> str:
    """The host's primary address, without relying on hostname resolution."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(_CHUNK)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        with contextlib.suppress(Exception):
            writer.close()
            await writer.wait_closed()


async def start_gateway(
    target_host: str,
    target_port: int,
    *,
    scheme: str = "http",
    bind_host: str | None = None,
    bind_port: int = 0,
) -> TargetGateway:
    host = bind_host or detect_host_ip()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection(target_host, target_port)
        except OSError:
            with contextlib.suppress(Exception):
                writer.close()
            return
        await asyncio.gather(
            _pipe(reader, up_writer),
            _pipe(up_reader, writer),
            return_exceptions=True,
        )

    server = await asyncio.start_server(handle, host=host, port=bind_port)
    sockets = server.sockets or []
    port = sockets[0].getsockname()[1] if sockets else bind_port
    return TargetGateway(
        server=server,
        host=host,
        port=int(port),
        target_host=target_host,
        target_port=target_port,
        scheme=scheme,
    )
