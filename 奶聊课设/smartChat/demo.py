"""Run with Python 3.10, websockets, OpenSSL and a local Qwen model. Uses temporary data."""

import argparse
import base64
from collections import deque
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time

from server.config import DEFAULT_AGENT_MODEL
from shared.protocol import RESPONSE_FRAME_LIMIT, encode
from websockets.sync.client import connect


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGNkaGhgwAaYsIoOWgkAzIgBEFCQDcoAAAAASUVORK5CYII="
ENV = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "HF_HUB_DISABLE_PROGRESS_BARS": "1"}


def check(condition, description):
    if not condition:
        raise RuntimeError(description)


def stage(title):
    print(f"\n━━ {title} ━━", flush=True)


class Process:
    """读取真实子进程输出。每次匹配只消费到目标行，保留后续推送。"""

    def __init__(self, stack, name, module, *args):
        self.name = name
        self.lines = queue.Queue()
        self.tail = deque(maxlen=10)
        self.proc = subprocess.Popen(
            [sys.executable, "-u", "-m", module, *map(str, args)], cwd=ROOT, env=ENV,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", bufsize=1,
        )
        stack.callback(self.close)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.proc.stdout:
            self.tail.append(line.rstrip())
            self.lines.put(line.rstrip())
        self.lines.put(None)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.reader.join()
        self.proc.stdin.close()
        self.proc.stdout.close()

    def write(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def expect(self, pattern, timeout=20):
        deadline = time.monotonic() + timeout
        recent = []
        while time.monotonic() < deadline:
            try:
                line = self.lines.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                break
            recent = (recent + [line])[-8:]
            if re.search(pattern, line):
                print(f"  {self.name} ‹ {line}", flush=True)
                return line
            if "请求失败：" in line or "Agent 暂时无法回答" in line:
                break
        raise RuntimeError(f"{self.name} 等待 {pattern!r} 失败。最近输出 {recent}")

    def command(self, line, expected):
        print(f"  {self.name} › {line}", flush=True)
        self.write(line)
        return self.expect(expected)


class WebPeer:
    """使用浏览器的 WebSocket 文本帧协议，保存真实推送供场景核对。"""

    def __init__(self, stack, url, tls=None):
        self.ws = stack.enter_context(connect(url, ssl=tls, proxy=None, max_size=RESPONSE_FRAME_LIMIT))
        self.events = []
        self.sequence = 0

    def request(self, action, **fields):
        self.sequence += 1
        rid = str(self.sequence)
        self.ws.send(json.dumps(dict(type="request", request_id=rid, action=action, **fields),
                                ensure_ascii=False))
        while True:
            frame = json.loads(self.ws.recv(timeout=20))
            if frame["type"] == "event":
                self.events.append(frame)
                continue
            check(frame["request_id"] == rid, "响应与请求 ID 不匹配")
            if not frame["ok"]:
                raise ValueError(frame["error"])
            return frame["data"]

    def messages(self, **fields):
        return [e["message"] for e in self.events if e["event"] == "message_created"
                and all(e.get(key) == value for key, value in fields.items())]

    def acknowledge(self, user_id):
        self.request("ping")  # 此响应前的实时推送、登录补发均已读入。
        ids = [m["message_id"] for m in self.messages() if m["sender_id"] != user_id]
        for mid in ids:
            self.request("ack", message_id=mid)
        self.events.clear()


def denied(peer, action, reason, **fields):
    try:
        peer.request(action, **fields)
    except ValueError as exc:
        check(reason in str(exc), f"{action} 拒绝原因异常：{exc}")
        print(f"  服务端拒绝 {action} › {exc}")
        return
    raise RuntimeError(f"{action} 应被服务端拒绝")


def create_certs(directory):
    openssl = Path(sys.prefix) / "Library/bin/openssl.exe"
    if not openssl.is_file():
        openssl = shutil.which("openssl")
    check(openssl, "This demo requires OpenSSL on PATH or in the active Python environment")
    (directory / "req.cnf").write_text("[req]\ndistinguished_name=dn\n[dn]\n", encoding="ascii")
    (directory / "server.ext").write_text(
        "subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n",
        encoding="ascii")
    commands = [
        ["req", "-config", "req.cnf", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=SmartChat-Demo-CA", "-keyout", "ca.key", "-out", "ca.pem",
         "-addext", "basicConstraints=critical,CA:TRUE"],
        ["req", "-config", "req.cnf", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=smartchat",
         "-keyout", "server.key", "-out", "server.csr"],
        ["x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
         "-days", "1", "-extfile", "server.ext", "-out", "server.pem"],
    ]
    for args in commands:
        result = subprocess.run([openssl, *args], cwd=directory, capture_output=True)
        check(result.returncode == 0, result.stderr.decode(errors="replace"))


class Room:
    def __init__(self, stack, directory, password, model, *, secure=False, interval=0):
        self.stack, self.password = stack, password
        self.db = directory / "chat.db"
        self.ca = directory / "ca.pem" if secure else None
        self.tls = ssl.create_default_context(cafile=str(self.ca)) if secure else None
        cert = ["--tls-cert", directory / "server.pem", "--tls-key", directory / "server.key"] if secure else []
        self.server = Process(stack, "TCP", "server.main", "--database", self.db, "--port", 0,
                              "--agent-model", model, "--summary-interval", interval, *cert)
        stack.push(self.report_failure)
        self.port = self.port_from(self.server)
        upstream = ["--tcp-ca", self.ca] if secure else []
        gateway = Process(stack, "网关", "server.network.ws_gateway", "--port", 0, "--tcp-port",
                          self.port, *cert, *upstream)
        self.url = f"{'wss' if secure else 'ws'}://{HOST}:{self.port_from(gateway)}/"

    def report_failure(self, exc_type, exc, traceback):
        if exc_type:
            print("服务端最近输出", *list(self.server.tail), sep="\n", file=sys.stderr)

    @staticmethod
    def port_from(process):
        line = process.expect(r"监听 \('127\.0\.0\.1', \d+\)")
        return int(re.search(r"'127\.0\.0\.1', (\d+)", line)[1])

    def cli(self, name, role, register=False):
        flags = ["--tls-ca", self.ca] if self.ca else []
        if register:
            flags.append("--register")
        client = Process(self.stack, name, "clients.cli_client", "--username", name,
                         "--port", self.port, *flags)
        client.write(self.password)
        client.expect(f"{name} 已进入公共群，角色 {role}")
        return client

    def web(self, name, action="login"):
        peer = WebPeer(self.stack, self.url, self.tls)
        profile = peer.request(action, username=name, password=self.password)
        print(f"  WebSocket › {name} {action}，账号 #{profile['user_id']}，角色 {profile['role']}")
        return peer, profile["user_id"]


def msg_id(line):
    return int(re.search(r"\] #(\d+) ", line)[1])


def framing(room):
    # 在中文字符的 UTF-8 编码中间分段，再将后两条请求合并写入同一个流。
    login = encode(dict(type="request", action="login", request_id="登录", username="Bob", password=room.password))
    cut = login.index("登".encode()) + 1
    pings = [encode(dict(type="request", action="ping", request_id=rid)) for rid in ("p1", "p2")]
    with socket.create_connection((HOST, room.port), timeout=10) as sock, sock.makefile("rb") as stream:
        sock.sendall(login[:cut])
        sock.sendall(login[cut:] + b"".join(pings))
        for rid in ("登录", "p1", "p2"):
            while True:
                frame = json.loads(stream.readline())
                if frame["type"] == "response":
                    break
            check(frame["request_id"] == rid and frame["ok"], "分段或连续请求的响应关联错误")
            if rid != "登录":
                check(frame["data"]["reply"] == "pong", "PING 响应缺少 PONG")
    print("  中文登录帧分段写入，随后连续发送的两条 PING 均收到对应 PONG")


def chat_and_media(room, directory):
    stage("1　三个独立连接 · 注册登录、在线名单、角色帮助和 RTT")
    bob = room.cli("Bob", "owner")
    framing(room)
    alice = room.cli("Alice", "member", register=True)
    charlie, uid = room.web("Charlie", "register")
    bob.command("/online", "在线：Alice、Bob、Charlie")
    check("/mute" not in alice.command("/help", "可用指令"), "成员帮助显示了管理指令")
    alice.command("/ping", r"RTT [\d.]+ ms")
    alice.command("/未知", "未知指令")
    alice.command("//help", r"Alice> /help$")
    guest = WebPeer(room.stack, room.url)
    denied(guest, "online", "请先")
    denied(guest, "login", "密码错误", username="Alice", password="wrong")
    guest.ws.close()

    stage("2　中文群聊、表情、私聊与按会话查询")
    public = "读书会周五在青竹厅举行 👋"
    pub = msg_id(bob.command(public.replace("👋", ":wave:"), public))
    alice.expect(public)
    secret = "读书会私聊暗号是银杉"
    dm = msg_id(alice.command("/msg Bob " + secret, secret))
    bob.expect(secret)
    charlie.request("send", body="网页协议端也收到安排了 😊")
    alice.expect("Charlie> 网页协议端也收到安排了 😊")
    charlie.request("private_message", recipient="Alice", body="这是给 Alice 的回信")
    alice.expect("私聊 → Alice.*这是给 Alice 的回信")
    via_public = [m["body"] for m in charlie.messages() if m["message_id"] == pub]
    check(via_public == [public], "跨网关应恰好收到一次 CLI 公屏推送")
    alice.command("/dmsearch Bob 读书会", "搜索结果（1 条）")
    alice.expect(secret)
    bob.command("/dmhistory Alice 10", "历史记录（1 条）")
    bob.expect(secret)
    check([m["message_id"] for m in charlie.request("search", keyword="读书会")["messages"]] == [pub],
          "公共群搜索范围错误")
    check(not charlie.request("history", recipient="Bob")["messages"], "第三人看到了私聊")
    check(dm not in [m["message_id"] for m in charlie.messages()], "私聊推送到了第三人")
    print(f"  Charlie 搜索命中公共群 #{pub}；Alice 与 Bob 的私聊 #{dm} 只在两人会话内可见")

    stage("3　群聊和私聊图片双向传输、下载权限、撤回")
    source = directory / "读书会 图片.png"
    source.write_bytes(base64.b64decode(PNG))
    for private in (False, True):
        cmd = "/dmimage Charlie" if private else "/image"
        mid = msg_id(alice.command(f'{cmd} "{source}"', r"Alice> \[图片 #"))
        check(charlie.request("download", attachment_id=mid)["data"] == PNG, "WebSocket 收图内容错误")
        target = {"recipient": "Alice"} if private else {}
        uploaded = charlie.request("image", filename="回信.png", data=PNG, **target)
        aid = uploaded["attachment_id"]
        alice.expect(rf"Charlie> \[图片 #{aid}\]")
        dest = directory / f"下载 {aid}.png"
        alice.command(f'/download {aid} "{dest}"', "附件已保存至")
        check(dest.read_bytes() == source.read_bytes(), "CLI 下载内容错误")
    bob.command(f'/download {mid} "{directory / "越权.png"}"', "附件不可用")
    denied(charlie, "recall", "自己账号", message_id=mid)
    alice.command(f"/recall #{mid}", f"消息 #{mid} 已撤回")
    denied(charlie, "download", "附件不可用", attachment_id=mid)
    check(any(e.get("event") == "message_recalled" and e["message_id"] == mid for e in charlie.events),
          "私聊图片撤回通知缺失")
    alice.command(f"/recall {mid}", "此前已撤回")
    print("  两种会话的下载字节均与原图一致")

    stage("4　管理员授权、禁言、解除和自动到期")
    alice.command("/mute Charlie", "权限不足")
    bob.command("/op Alice", "已执行 /op Alice")
    alice.command("/help", "/mute")
    alice.command("/mute Bob", "权限不足")
    alice.command("/op Charlie", "已执行 /op Charlie")
    check(charlie.request("role")["role"] == "admin", "管理员授权未作用于在线连接")
    denied(charlie, "unregister", "只有群主", target="Bob")
    bob.command("/deop Charlie", "已执行 /deop Charlie")
    alice.command("/mute Charlie 2s", "已执行 /mute Charlie")
    denied(charlie, "send", "禁言", body="被禁言时尝试公屏")
    charlie.request("private_message", recipient="Bob", body="禁言期间仍可私聊")
    bob.expect("Charlie> 禁言期间仍可私聊")
    time.sleep(2.1)
    charlie.request("send", body="限时禁言已到期")
    bob.expect("Charlie> 限时禁言已到期")
    alice.command("/mute Charlie", "已执行 /mute Charlie")
    alice.command("/unmute Charlie", "已执行 /unmute Charlie")
    alice.command("/mute Charlie", "已执行 /mute Charlie")
    denied(charlie, "unregister", "只有群主", target="Bob")
    charlie.acknowledge(uid)
    charlie.ws.close()
    bob.expect("Charlie 已离线")
    return bob, alice, pub, dm


def manual_agent(room, alice, bob, pub, dm, timeout):
    stage("5　本地 Qwen · 群聊问答、工具检索、手动总结、提取待办")
    observer, uid = room.web("Charlie")
    question = '@Agent 搜索 “读书会”'
    trigger = msg_id(alice.command(question, re.escape(question)))
    bob.command("/msg Alice 模型推理期间也可以聊天", "Bob> 模型推理期间也可以聊天")
    first_reply = alice.expect(r"\[AI\] Agent> @Alice", timeout)
    record = observer.request("history", limit=1)["messages"][0]
    check(record["message_id"] == msg_id(first_reply) and "青竹厅" in record["body"] and "银杉" not in record["body"],
          f"搜索答复未正确引用公共群记录：{record['body']}")
    with closing(sqlite3.connect(room.db)) as db:
        row = db.execute("SELECT conversation_id, hit_ids, context_ids FROM agent_tool_calls "
                         "WHERE trigger_message_id=? AND tool='search_messages' AND error IS NULL",
                         (trigger,)).fetchone()
    check(row and row[0] == "public" and pub in json.loads(row[2]) and dm not in json.loads(row[1]),
          "Agent 搜索结果或上下文范围不正确")
    print(f"  search_messages 会话={row[0]} 命中={row[1]} 送入模型={row[2]}")

    for prompt, required in [
        ("@agent 读书会在哪个厅举行？只回答地点。", "青竹厅"),
        ("@Agent 总结最近 10 条聊天记录", "读书会"),
        ("@Agent 提取最近 1 条记录中的待办", "投影仪"),
    ]:
        if "待办" in prompt:
            source = msg_id(bob.command("请 Alice 周五前借好投影仪。", "Bob> 请 Alice 周五前借好投影仪"))
        alice.command(prompt, re.escape(prompt))
        line = alice.expect(r"\[AI\] Agent> @Alice", timeout)
        answer = observer.request("history", limit=1)["messages"][0]
        check(answer["message_id"] == msg_id(line) and required in answer["body"] and "银杉" not in answer["body"],
              f"模型答复需核对：{answer['body']}")
        if "待办" in prompt:
            check(f"来源：#{source}" in answer["body"] and "负责人：Alice" in answer["body"],
                  f"待办来源或负责人不符：{answer['body']}")
        # CLI 的多行正文第一行带消息头，余下正文从结构化历史完整展示。
        if "\n" in answer["body"]:
            print(answer["body"].split("\n", 1)[1])
    observer.acknowledge(uid)
    observer.ws.close()
    bob.expect("Charlie 已离线")


def offline(alice, bob, directory):
    stage("6　离线期间同时产生群消息、私聊、图片和撤回")
    public = msg_id(alice.command("离线公告：周五见", "Alice> 离线公告"))
    direct = msg_id(alice.command("/msg Charlie 离线私信", "Alice> 离线私信"))
    image = msg_id(alice.command(f'/dmimage Charlie "{directory / "读书会 图片.png"}"', r"Alice> \[图片 #"))
    recall = msg_id(alice.command("撤回这条过期公告", "Alice> 撤回这条过期公告"))
    alice.command(f"/recall {recall}", f"消息 #{recall} 已撤回")
    alice.command("/search 过期公告", "搜索结果（0 条）")
    for cli in (alice, bob):
        cli.write("/quit")
        check(cli.proc.wait(timeout=20) == 0, f"{cli.name} /quit 退出失败")
    return [public, direct, image, recall]


def resume(room, pending, timeout):
    stage("7　重启后切换 TLS 和 WSS · 证书、离线补发、确认和权限恢复")
    for context, name in [(ssl.create_default_context(), HOST), (room.tls, "wrong.example")]:
        with socket.create_connection((HOST, room.port), timeout=10) as raw:
            try:
                with context.wrap_socket(raw, server_hostname=name):
                    raise RuntimeError("无效的证书信任或主机名通过了校验")
            except ssl.SSLCertVerificationError as exc:
                print(f"  TLS 按预期拒绝连接 › {exc.verify_message}")
    charlie, uid = room.web("Charlie")
    charlie.request("ping")
    replay = charlie.messages(replayed=True)
    # 调度器也可在登录前发布摘要，只筛选本场景明确制造的离线消息。
    batch = [m for m in replay if m["message_id"] in pending]
    check([m["message_id"] for m in batch] == pending, "离线消息顺序或数量错误")
    check(batch[-1]["body"] == "[已撤回]" and batch[1]["recipient"] == "Charlie", "离线消息内容错误")
    check(charlie.request("download", attachment_id=batch[2]["attachment_id"])["data"] == PNG, "离线图片损坏")
    for m in batch:
        print(f"  Charlie 补收 #{m['message_id']} {m['conversation_id']} › {m['body']}")
    charlie.acknowledge(uid)
    charlie.ws.close()
    charlie, _ = room.web("Charlie")
    charlie.request("ping")
    check(not any(m["message_id"] in pending for m in charlie.messages(replayed=True)), "已 ACK 消息被重复补发")
    denied(charlie, "send", "禁言", body="重启后尝试发言")
    alice = room.cli("Alice", "admin")
    bob = room.cli("Bob", "owner")
    alice.command("/unmute Charlie", "已执行 /unmute Charlie")
    bob.command("/deop Alice", "已执行 /deop Alice")
    alice.command("/op Charlie", "权限不足")
    charlie.request("send", body="WSS 与 TCP/TLS 互通")
    alice.expect("Charlie> WSS 与 TCP/TLS 互通")
    bob.command("/history 1000", "历史记录（")
    bob.expect("Charlie> WSS 与 TCP/TLS 互通")

    stage("8　等待真实定时摘要 · 核对覆盖范围、模型输出和工具日志")
    last = charlie.request("send", body="本轮演示资料已齐，明天交给老师。")["message_id"]
    end = time.monotonic() + timeout
    with closing(sqlite3.connect(room.db)) as db:
        while time.monotonic() < end:
            summaries = db.execute("SELECT first_source_id, last_source_id, body FROM agent_summaries "
                                   "JOIN messages USING(message_id) ORDER BY last_source_id").fetchall()
            if summaries and summaries[-1][1] >= last:
                break
            time.sleep(1)
        else:
            raise RuntimeError("定时总结未覆盖最后一条消息")
        previous = 0
        for first, last_id, body in summaries:
            check(previous < first <= last_id and "银杉" not in body, "定时总结范围或私聊隔离异常")
            previous = last_id
            print(f"  {body}")
        check(db.execute("SELECT count(*) FROM agent_tool_calls WHERE trigger_message_id IS NULL "
                         "AND tool='read_history' AND error IS NULL").fetchone()[0], "缺少定时调用记录")
    print(run_module("server.main", "--database", room.db, "--show-tool-calls").strip())
    return previous


def history_capacity(room):
    stage("9　按会话实测查询上限 · 公共群和私聊各发送 1001 条")
    bob, _ = room.web("Bob")
    for action, fields in [("send", {}), ("private_message", {"recipient": "Alice"})]:
        ids = []
        for n in range(1, 1002):
            ids.append(bob.request(action, body=f"历史容量样本 {n}", **fields)["message_id"])
        history = bob.request("history", limit=1000, **fields)["messages"]
        check([m["message_id"] for m in history] == ids[1:], "历史数量或排序不正确")
        denied(bob, "history", "1000", limit=1001, **fields)
        print(f"  {history[0]['conversation_id']} 返回最近 1000 条，#{ids[1]} 至 #{ids[-1]}")
        bob.events.clear()
    bob.ws.close()


def delete_accounts(room):
    stage("10　主动退出、异常断线与注销 · 同名新账号隔离")
    bob = room.cli("Bob", "owner")
    # 两个连接只计一个在线账号。等待最后一个连接关闭才会触发离线。
    first, _ = room.web("Charlie")
    ws, _ = room.web("Charlie")
    first.request("ping")  # 读完容量场景遗留的登录补发后再关闭连接。
    first.ws.close()
    check("Charlie" in ws.request("online")["users"], "关闭一个连接导致整个账号离线")
    # 终止 CLI 进程，演示没有机会发送 /quit 的断线。
    extra = room.cli("Visitor", "member", register=True)
    extra.proc.kill()
    bob.expect("Visitor 已离线")
    bob.command("/unregister Visitor", "已注销账号 Visitor")
    ws.request("unregister")
    bob.expect("Charlie 已离线")
    guest = WebPeer(room.stack, room.url, room.tls)
    denied(guest, "login", "密码错误", username="Charlie", password=room.password)
    guest.ws.close()
    alice = room.cli("Alice", "member")
    bob.command("/unregister Alice", "已注销账号 Alice")
    alice.expect("账号 Alice 已注销")
    replacement, _ = room.web("Alice", "register")
    check(not replacement.request("history", recipient="Bob")["messages"], "新账号继承了旧私聊")
    print("  同名 Alice 重新注册后，与 Bob 的私聊历史为空")
    bob.command("/unregister", "账号 Bob 已注销")


def run_module(module, *args, input_text=None):
    result = subprocess.run([sys.executable, "-m", module, *map(str, args)], cwd=ROOT, env=ENV,
                            input=input_text, capture_output=True, encoding="utf-8", timeout=30)
    check(result.returncode == 0, result.stderr or result.stdout)
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-model", type=Path, default=DEFAULT_AGENT_MODEL, help="本地 Qwen 缓存或快照目录")
    parser.add_argument("--agent-timeout", type=int, default=600, help="每次模型回复或定时总结最多等待秒数")
    args = parser.parse_args()
    if args.agent_timeout < 1:
        parser.error("--agent-timeout 须为正数")
    with tempfile.TemporaryDirectory(prefix="smartchat-demo-") as temp:
        directory = Path(temp)
        password = secrets.token_urlsafe(18)
        create_certs(directory)
        db = directory / "chat.db"
        print(f"演示数据库 {db}，所有监听端口由系统临时分配。")
        print(run_module("server.main", "--database", db, "--init-owner", "Bob",
                         input_text=password + "\n").strip())
        with ExitStack() as stack:
            room = Room(stack, directory, password, args.agent_model)
            bob, alice, pub, dm = chat_and_media(room, directory)
            manual_agent(room, alice, bob, pub, dm, args.agent_timeout)
            pending = offline(alice, bob, directory)
        with ExitStack() as stack:
            room = Room(stack, directory, password, args.agent_model, secure=True, interval=5)
            cursor = resume(room, pending, args.agent_timeout)
        with ExitStack() as stack:
            room = Room(stack, directory, password, args.agent_model, secure=True)
            with closing(sqlite3.connect(db)) as conn:
                check(conn.execute("SELECT MAX(last_source_id) FROM agent_summaries").fetchone()[0] == cursor,
                      "重启后摘要进度丢失")
            history_capacity(room)
            delete_accounts(room)
        print("\n全部 10 个场景通过。临时账号、数据库和证书随演示结束清理。")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"演示失败：{exc}")
