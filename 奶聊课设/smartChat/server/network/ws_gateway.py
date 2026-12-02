"""浏览器端每个 WebSocket 文本消息对应后端一行 JSON。"""

import argparse
import asyncio
from contextlib import suppress
from functools import partial
import json
import ssl

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from server.config import DEFAULT_HOST, DEFAULT_PORT
from shared.protocol import FRAME_LIMIT, RESPONSE_FRAME_LIMIT, encode


async def to_tcp(ws: ServerConnection, writer: asyncio.StreamWriter):
    async for message in ws:
        if not isinstance(message, str):
            await ws.close(1003, "Expected a text message")
            return
        try:
            frame = json.loads(message)
            if not isinstance(frame, dict):
                raise ValueError
            line = encode(frame)
        except (ValueError, RecursionError):
            await ws.close(1007, "Expected one UTF-8 JSON object")
            return
        if len(line) - 1 > FRAME_LIMIT:
            await ws.close(1009, "Request too large")
            return
        writer.write(line)
        await writer.drain()


async def to_browser(reader: asyncio.StreamReader, ws: ServerConnection):
    while True:
        line = await reader.readline()
        if not line.endswith(b"\n"):
            await ws.close(1011, "TCP session ended")
            return
        await ws.send(line[:-1], text=True)


async def bridge(ws: ServerConnection, *, host: str, port: int, tls: ssl.SSLContext | None):
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, limit=RESPONSE_FRAME_LIMIT, ssl=tls), timeout=10
        )
    except (OSError, asyncio.TimeoutError):
        await ws.close(1011, "TCP service unavailable")
        return
    tasks = [asyncio.create_task(to_tcp(ws, writer)), asyncio.create_task(to_browser(reader, ws))]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except ConnectionClosed:
        pass
    except (OSError, ValueError):
        await ws.close(1011, "TCP connection error")
    finally:
        for task in tasks:
            task.cancel()
        writer.close()
        await asyncio.gather(*tasks, return_exceptions=True)
        with suppress(OSError):
            await writer.wait_closed()


async def main():
    parser = argparse.ArgumentParser(description="smartChat WebSocket 网关")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--tcp-host", default=DEFAULT_HOST)
    parser.add_argument("--tcp-port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--tls-cert", help="浏览器 WSS 服务端证书")
    parser.add_argument("--tls-key", help="浏览器 WSS 服务端私钥")
    parser.add_argument("--tcp-ca", help="启用到 TCP 服务端的 TLS，并指定信任的 CA")
    args = parser.parse_args()
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert 与 --tls-key 必须成对指定")
    tls = None
    if args.tls_cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(args.tls_cert, args.tls_key)
    upstream_tls = ssl.create_default_context(cafile=args.tcp_ca) if args.tcp_ca else None
    handler = partial(bridge, host=args.tcp_host, port=args.tcp_port, tls=upstream_tls)
    async with serve(handler, args.host, args.port, ssl=tls, max_size=FRAME_LIMIT, compression=None) as server:
        print(f"WebSocket 监听 {server.sockets[0].getsockname()}，上游 {args.tcp_host}:{args.tcp_port}", flush=True)
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
