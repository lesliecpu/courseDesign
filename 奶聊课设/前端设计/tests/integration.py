"""原后端 + Qt 桥接的协议回归。仅使用标准库、PySide6 和临时数据库。"""
import base64
import json
import os
from pathlib import Path
import queue
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGNkaGhgwAaYsIoOWgkAzIgBEFCQDcoAAAAASUVORK5CYII="


class Peer:
    def __init__(self, endpoint, origin):
        u = urlparse(endpoint)
        self.sock = socket.create_connection((u.hostname, u.port), timeout=8)
        self.stream = self.sock.makefile("rb")
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET / HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                           f"Origin: {origin}\r\n\r\n").encode())
        status = self.stream.readline()
        assert b"101" in status, status
        while self.stream.readline() != b"\r\n":
            pass
        self.events = []
        self.sequence = 0

    def send_frame(self, payload, opcode=1):
        mask = os.urandom(4)
        length = len(payload)
        header = bytes([0x80 | opcode])
        if length < 126:
            header += bytes([0x80 | length])
        elif length < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", length)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", length)
        self.sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def receive(self):
        accumulated = bytearray()
        while True:
            header = self.stream.read(2)
            if len(header) != 2:
                raise EOFError("WebSocket closed")
            opcode, length = header[0] & 15, header[1] & 127
            if length == 126:
                length = struct.unpack("!H", self.stream.read(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self.stream.read(8))[0]
            payload = self.stream.read(length)
            if opcode == 9:
                self.send_frame(payload, 10)
                continue
            if opcode == 8:
                raise EOFError("WebSocket closed")
            if opcode in (0, 1):
                accumulated.extend(payload)
                if header[0] & 0x80:
                    return json.loads(accumulated)

    def request(self, action, **fields):
        self.sequence += 1
        rid = str(self.sequence)
        self.send_frame(json.dumps(dict(type="request", request_id=rid, action=action, **fields),
                                   ensure_ascii=False).encode())
        while True:
            frame = self.receive()
            if frame["type"] == "event":
                self.events.append(frame)
                continue
            assert frame["request_id"] == rid, frame
            if not frame["ok"]:
                raise ValueError(frame["error"])
            return frame["data"]

    def close(self):
        self.stream.close()
        self.sock.close()


def denied(peer, action, **fields):
    try:
        peer.request(action, **fields)
    except ValueError:
        return
    raise AssertionError(f"Expected permission rejection: {action}")


def main():
    peers = []
    with tempfile.TemporaryDirectory(prefix="smartchat-frontend-test-") as temp:
        missing_model = Path(temp) / "missing-model"
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "app.py"), "--serve", "--local-backend",
             "--local-database", str(Path(temp) / "test.db"), "--agent-model", str(missing_model)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
            env={**os.environ, "PYTHONUTF8": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        output = queue.Queue()
        def read():
            for line in process.stdout:
                output.put(line)
        threading.Thread(target=read, daemon=True).start()
        try:
            deadline = time.monotonic() + 25
            origin = None
            while time.monotonic() < deadline:
                line = output.get(timeout=25)
                match = re.search(r"http://127\.0\.0\.1:\d+", line)
                if match:
                    origin = match[0]
                    break
            assert origin, "No local HTTP URL"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            config = json.loads(opener.open(origin + "/config.json").read())
            for asset in ("/", "/app.js", "/styles.css"):
                assert opener.open(origin + asset).status == 200
            def peer(name):
                p = Peer(config["endpoint"], origin)
                peers.append(p)
                p.request("login", username=name, password="123")
                return p
            bob, alice, charlie = [peer(name) for name in ("Bob", "Alice", "Charlie")]
            assert set(bob.request("online")["users"]) == {"Bob", "Alice", "Charlie"}
            print("PASS three authenticated clients + static assets")
            public = bob.request("send", body="前端回归：中文 🌿\n第二行")["message_id"]
            for p in (alice, charlie):
                p.request("ping")
                assert any(e.get("message", {}).get("message_id") == public for e in p.events)
            private = bob.request("private_message", recipient="Alice", body="only Alice")["message_id"]
            alice.request("ping")
            charlie.request("ping")
            assert any(e.get("message", {}).get("message_id") == private for e in alice.events)
            assert not any(e.get("message", {}).get("message_id") == private for e in charlie.events)
            assert private not in [m["message_id"] for m in charlie.request("history", recipient="Alice")["messages"]]
            print("PASS group broadcast + private-message isolation")
            image = bob.request("image", recipient="Alice", filename="test.png", data=PNG)["attachment_id"]
            assert alice.request("download", attachment_id=image)["data"] == PNG
            denied(charlie, "download", attachment_id=image)
            assert bob.request("recall", message_id=image)["changed"]
            denied(alice, "download", attachment_id=image)
            assert any(m.get("recalled_at") for m in alice.request("history", recipient="Bob")["messages"] if m["message_id"] == image)
            assert any(m["message_id"] == public for m in alice.request("search", keyword="前端回归")["messages"])
            print("PASS image bytes + download permissions + recall + history/search")
            denied(alice, "mute", target="Bob")
            bob.request("mute", target="Alice", seconds=600)
            denied(alice, "send", body="muted")
            alice.request("private_message", recipient="Bob", body="private allowed")
            bob.request("unmute", target="Alice")
            alice.request("send", body="unmuted")
            print("PASS permissions + mute/unmute + private during mute")
            charlie.close()
            offline = bob.request("private_message", recipient="Charlie", body="offline delivery")["message_id"]
            charlie = peer("Charlie")
            charlie.request("ping")
            assert any(e.get("replayed") and e.get("message", {}).get("message_id") == offline for e in charlie.events)
            charlie.request("ack", message_id=offline)
            charlie.close()
            charlie = peer("Charlie")
            charlie.request("ping")
            assert not any(e.get("message", {}).get("message_id") == offline for e in charlie.events)
            print("PASS offline replay + ACK persistence")
            bob.request("send", body="@Agent 请总结讨论")
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                bob.request("ping")
                if any(e.get("event") == "agent_notice" for e in bob.events):
                    break
                time.sleep(.1)
            assert any(e.get("event") == "agent_notice" for e in bob.events)
            assert str(missing_model.resolve()) in (ROOT / ".runtime" / "backend.log").read_text(encoding="utf-8")
            assert alice.request("send", body="模型不可用时聊天正常")["message_id"]
            print("PASS model-unavailable notice + chat remains functional")
            print("ALL INTEGRATION CHECKS PASSED")
        finally:
            for p in peers:
                p.close()
            # Windows process tree cleanup, scoped to the test-owned launcher PID.
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
            else:
                process.terminate()
            process.wait(timeout=10)
            process.stdout.close()


if __name__ == "__main__":
    main()
