import argparse
import asyncio
import base64
from contextlib import suppress
import sys
import ssl
import threading
import time
from getpass import getpass
from uuid import uuid4
from pathlib import Path

from server.config import DEFAULT_HOST, DEFAULT_PORT
from shared.protocol import RESPONSE_FRAME_LIMIT, encode, read_frame
from clients.commands import help_text, parse_line
from shared.media import decode_image, MAX_IMAGE_BYTES


def show_message(record: dict):
    channel = f"私聊 → {record['recipient']}" if record.get("recipient") else "公共群"
    sender = "[AI] Agent" if record["content_type"] in ("agent_text", "agent_summary") else record["sender"]
    text = record["body"]
    if record.get("attachment_id"):
        text = f"[图片 #{record['attachment_id']}] {text}"
    print(f"[{channel}] [{record['timestamp']}] #{record['message_id']} {sender}> {text}",
          flush=True)


def stdin_lines() -> asyncio.Queue:
    """终端读取可以阻塞。断线时允许 CLI 直接退出。"""
    loop = asyncio.get_running_loop()
    lines = asyncio.Queue()

    def read_input():
        for line in sys.stdin:
            loop.call_soon_threadsafe(lines.put_nowait, line.rstrip("\r\n"))
        loop.call_soon_threadsafe(lines.put_nowait, None)

    threading.Thread(target=read_input, daemon=True).start()
    return lines


class Client:
    def __init__(self, writer: asyncio.StreamWriter):
        self.writer = writer
        self.pending: dict[str, asyncio.Future] = {}
        self.username = ""
        self.received_ids: set[int] = set()
        self.last_ack_id = None
        self.acks_confirmed = asyncio.Event()
        self.acks_confirmed.set()

    async def receive(self, reader: asyncio.StreamReader):
        while True:
            frame = await read_frame(reader)
            if frame["type"] == "event" and frame.get("event") == "message_created":
                record = frame["message"]
                if record["sender_id"] is None or record["sender"].casefold() != self.username.casefold():
                    mid = record["message_id"]
                    if mid not in self.received_ids:
                        show_message(record)
                        self.received_ids.add(mid)
                    # 接收循环继续读响应，不能在这里等待自己的 ACK 响应。
                    self.last_ack_id = uuid4().hex
                    self.acks_confirmed.clear()
                    self.writer.write(encode({"type": "request", "request_id": self.last_ack_id,
                                              "action": "ack", "message_id": mid}))
                    await self.writer.drain()
                else:
                    show_message(record)
            elif frame["type"] == "event" and frame.get("event") == "account_deleted":
                print(f"账号 {frame['username']} 已注销，本次连接已结束。", flush=True)
                return
            elif frame["type"] == "event" and frame.get("event") == "message_recalled":
                print(f"消息 #{frame['message_id']} 已撤回", flush=True)
            elif frame["type"] == "event" and frame.get("event") == "presence_changed":
                state = "上线" if frame["online"] else "离线"
                print(f"在线状态：{frame['username']} 已{state}", flush=True)
            elif frame["type"] == "event" and frame.get("event") == "agent_notice":
                print(frame["body"], flush=True)
            elif frame["type"] == "event" and frame.get("event") == "moderation":
                print(f"管理通知：{frame['actor']} 执行 /{frame['action']} {frame['target']}，"
                      f"你的公共群角色为 {frame['role']}。", flush=True)
            elif frame["type"] == "response":
                if frame["request_id"] == self.last_ack_id:
                    self.acks_confirmed.set()
                future = self.pending.get(frame["request_id"])
                if future is not None and not future.done():
                    future.set_result(frame)

    async def request(self, action: str, **fields) -> dict:
        request_id = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = future
        try:
            self.writer.write(encode({"type": "request", "request_id": request_id,
                                      "action": action, **fields}))
            await self.writer.drain()
            response = await future
        finally:
            self.pending.pop(request_id)
        if not response["ok"]:
            raise ValueError(response["error"])
        return response["data"]

    async def interact(self, username: str, password: str, register: bool):
        self.username = username
        joined = await self.request("register" if register else "login", username=username, password=password)
        print(f"{joined['username']} 已进入公共群，角色 {joined['role']}。输入 /help 查看指令。",
              flush=True)
        lines = stdin_lines()
        while True:
            line = await lines.get()
            if line is None:
                await self.acks_confirmed.wait()
                return
            try:
                action, fields = parse_line(line)
                if action == "quit":
                    await self.acks_confirmed.wait()
                    return
                if action == "skip":
                    continue
                if action == "help":
                    profile = await self.request("role")
                    print(help_text(profile["role"]), flush=True)
                    continue
                if action == "ping":
                    start = time.perf_counter()
                    result = await self.request("ping")
                    if result.get("reply") == "pong":
                        print(f"RTT {(time.perf_counter() - start) * 1000:.2f} ms", flush=True)
                    continue
                if action == "image":
                    path = Path(fields.pop("path"))
                    if not path.is_file():
                        raise ValueError("找不到图片文件")
                    with path.open("rb") as source:
                        raw = source.read(MAX_IMAGE_BYTES + 1)
                    if len(raw) > MAX_IMAGE_BYTES:
                        raise ValueError("图片超过 1 MiB")
                    fields.update(filename=path.name, data=base64.b64encode(raw).decode("ascii"))
                if action == "download":
                    destination = Path(fields.pop("path"))
                    result = await self.request(action, **fields)
                    data = decode_image(result["data"])
                    with destination.open("xb") as out:
                        out.write(data)
                    print(f"附件已保存至 {destination}", flush=True)
                    continue
                result = await self.request(action, **fields)
                if action in ("history", "search"):
                    label = "搜索结果" if action == "search" else "历史记录"
                    print(f"{label}（{len(result['messages'])} 条）", flush=True)
                    for record in result["messages"]:
                        show_message(record)
                elif action == "online":
                    print("在线：" + "、".join(result["users"]), flush=True)
                elif action == "unregister" and not result["self_deleted"]:
                    print(f"已注销账号 {result['deleted']}", flush=True)
                elif action == "recall" and not result["changed"]:
                    print(f"消息 #{result['message_id']} 此前已撤回", flush=True)
                elif "target" in result:
                    print(f"已执行 /{action} {result['target']}", flush=True)
            except (ValueError, OSError) as exc:
                print(f"请求失败：{exc}", flush=True)


async def run(host: str, port: int, username: str, password: str, register: bool, ca_file: str | None = None):
    context = ssl.create_default_context(cafile=ca_file) if ca_file else None
    reader, writer = await asyncio.open_connection(host, port, limit=RESPONSE_FRAME_LIMIT, ssl=context)
    client = Client(writer)
    tasks = [asyncio.create_task(client.receive(reader)),
             asyncio.create_task(client.interact(username, password, register))]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()
        with suppress(ConnectionError):
            await writer.wait_closed()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="smartChat 命令行客户端")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--username")
    parser.add_argument("--tls-ca", metavar="PEM", help="启用 TLS 并信任指定 CA")
    parser.add_argument("--register", action="store_true", help="创建新账号并登录")
    args = parser.parse_args()
    try:
        username = args.username or input("用户名：")
        password = getpass("密码：") if sys.stdin.isatty() else input("密码：")
        asyncio.run(run(args.host, args.port, username, password, args.register, args.tls_ca))
    except KeyboardInterrupt:
        pass
    except (EOFError, OSError, ValueError) as exc:
        sys.exit(f"连接已结束：{exc or '输入或连接已关闭'}")
