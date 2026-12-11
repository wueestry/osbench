import asyncio

import pytest

from osbench.net.target_gateway import start_gateway


@pytest.mark.asyncio
async def test_gateway_forwards_tcp():
    async def echo(reader, writer):
        while data := await reader.read(4096):
            writer.write(data)
            await writer.drain()
        writer.close()
        await writer.wait_closed()

    upstream = await asyncio.start_server(echo, "127.0.0.1", 0)
    upstream_port = upstream.sockets[0].getsockname()[1]
    gateway = await start_gateway(
        "127.0.0.1", upstream_port, bind_host="127.0.0.1"
    )
    try:
        assert gateway.url.startswith("http://127.0.0.1:")
        reader, writer = await asyncio.open_connection(gateway.host, gateway.port)
        writer.write(b"hello")
        await writer.drain()
        assert await reader.read(5) == b"hello"
        writer.close()
        await writer.wait_closed()
    finally:
        await gateway.close()
        upstream.close()
        await upstream.wait_closed()
