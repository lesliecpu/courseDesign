"""轻聊：PySide6 网页窗口、静态资源服务和逐连接 TCP 桥接。无需 Node/npm。"""
import argparse
import functools
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from PySide6.QtCore import QCoreApplication, QTimer, QUrl
from PySide6.QtNetwork import QHostAddress, QTcpSocket, QAbstractSocket, QNetworkProxy
from PySide6.QtWebSockets import QWebSocketServer

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT.parent / "smartChat"


class Bridge:
    """只转换帧；账号、权限、消息和 Agent 均由原 TCP 后端处理。"""
    def __init__(self, host, port):
        self.host, self.port = host, port
        self.server = QWebSocketServer("SmartChat local bridge", QWebSocketServer.NonSecureMode)
        if not self.server.listen(QHostAddress.LocalHost, 0):
            raise RuntimeError(self.server.errorString())
        self.peers = {}
        self.origin = ""
        self.server.originAuthenticationRequired.connect(self.check_origin)
        self.server.newConnection.connect(self.accept)

    def check_origin(self, authenticator):
        authenticator.setAllowed(authenticator.origin() == self.origin)

    def accept(self):
        ws = self.server.nextPendingConnection()
        tcp = QTcpSocket(self.server)
        # The configured TCP backend is reached directly, including LAN/VPN routes.
        # Do not inherit an HTTP proxy that cannot carry a raw TCP connection.
        tcp.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        state = {"tcp": tcp, "buffer": bytearray(), "queue": [], "queued": 0}
        self.peers[ws] = state

        def flush():
            for data in state["queue"]:
                tcp.write(data)
            state["queue"].clear()
            state["queued"] = 0

        def send(text):
            try:
                frame = json.loads(text)
                if not isinstance(frame, dict):
                    raise ValueError("需要 JSON 对象")
                data = (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
                if len(data) > 2 * 1024 * 1024:
                    raise ValueError("消息过大")
                if tcp.state() == QAbstractSocket.ConnectedState:
                    if tcp.bytesToWrite() > 4 * 1024 * 1024:
                        raise ValueError("发送过快")
                    tcp.write(data)
                else:
                    state["queued"] += len(data)
                    if state["queued"] > 2 * 1024 * 1024:
                        raise ValueError("发送过快")
                    state["queue"].append(data)
            except (ValueError, UnicodeError):
                ws.close()

        def receive():
            state["buffer"].extend(bytes(tcp.readAll()))
            while b"\n" in state["buffer"]:
                line, _, rest = state["buffer"].partition(b"\n")
                state["buffer"] = bytearray(rest)
                if len(line) > 16 * 1024 * 1024:
                    ws.close()
                    return
                try:
                    ws.sendTextMessage(line.decode("utf-8"))
                except UnicodeError:
                    ws.close()
                    return
            if len(state["buffer"]) > 16 * 1024 * 1024:
                ws.close()

        def close():
            if self.peers.pop(ws, None) is not None:
                tcp.abort()
                tcp.deleteLater()
                ws.deleteLater()

        ws.textMessageReceived.connect(send)
        ws.binaryMessageReceived.connect(lambda _: ws.close())
        ws.disconnected.connect(close)
        tcp.connected.connect(flush)
        tcp.readyRead.connect(receive)
        tcp.disconnected.connect(ws.close)
        def tcp_error(_):
            print(f"TCP 连接失败 {self.host}:{self.port}：{tcp.errorString()}",
                  file=sys.stderr, flush=True)
            ws.close()

        tcp.errorOccurred.connect(tcp_error)
        tcp.connectToHost(self.host, self.port)

    def close(self):
        for ws in list(self.peers):
            ws.close()
        self.server.close()


def start_backend(database_path=None, agent_model=None):
    """在独立数据库副本上启动原代码；不修改代码组的数据。"""
    if not (BACKEND / "server/main.py").is_file():
        raise RuntimeError(f"找不到后端：{BACKEND}")
    runtime = ROOT / ".runtime"
    runtime.mkdir(exist_ok=True)
    agent_config = runtime / "agent.json"
    config = json.loads(agent_config.read_text(encoding="utf-8")) if agent_config.is_file() else {}
    python = config.get("python") or sys.executable
    if not Path(python).is_file():
        raise RuntimeError(
            f"后端 Python 不存在：{python}。请修改 {agent_config} 中的 python 路径，"
            f"或移除此项以使用当前 Python（{sys.executable}）。")
    if agent_model is None:
        agent_model = config.get("model")
    database = Path(database_path).resolve() if database_path else runtime / "chat.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    if not database.exists():
        shutil.copy2(BACKEND / "data/smartchat.db", database)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    log = (runtime / "backend.log").open("a", encoding="utf-8")
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    command = [python, "-u", "-m", "server.main", "--port", str(port),
               "--database", str(database), "--summary-interval", "0"]
    if agent_model:
        command.extend(("--agent-model", str(Path(agent_model).expanduser().resolve())))
    process = subprocess.Popen(
        command,
        cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(80):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=.1):
                return process, log, port
        except OSError:
            if process.poll() is not None:
                break
            time.sleep(.1)
    process.terminate()
    process.wait(timeout=5)
    log.close()
    raise RuntimeError("后端启动失败，请查看 前端设计/.runtime/backend.log")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-backend", action="store_true", help="在独立数据库副本上启动原后端")
    parser.add_argument("--serve", action="store_true", help="只启动网页服务，打印浏览器地址")
    parser.add_argument("--tcp-host", default="127.0.0.1")
    parser.add_argument("--tcp-port", type=int, default=8765)
    parser.add_argument("--http-port", type=int, default=0)
    parser.add_argument("--local-database", help="配合 --local-backend 指定独立数据库，用于测试")
    parser.add_argument("--agent-model", type=Path, help="配合 --local-backend 指定本地 Qwen 模型目录")
    args = parser.parse_args()
    if args.agent_model and not args.local_backend:
        parser.error("--agent-model 仅能配合 --local-backend 使用")
    if args.serve:
        app = QCoreApplication(sys.argv[:1])
    else:
        from PySide6.QtWidgets import QApplication
        app = QApplication(sys.argv[:1])
    # Let Python handle Ctrl+C while Qt owns the event loop, then run cleanup.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    signal_timer = QTimer(app)
    signal_timer.timeout.connect(lambda: None)
    signal_timer.start(200)
    process = log = httpd = bridge = None
    try:
        if args.local_backend:
            process, log, args.tcp_port = start_backend(args.local_database, args.agent_model)
            args.tcp_host = "127.0.0.1"
        bridge = Bridge(args.tcp_host, args.tcp_port)
        config = {"endpoint": f"ws://127.0.0.1:{bridge.server.serverPort()}",
                  "localBackend": args.local_backend}

        class Handler(SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/config.json":
                    data = json.dumps(config).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    super().do_GET()

        httpd = ThreadingHTTPServer(("127.0.0.1", args.http_port),
                                   functools.partial(Handler, directory=str(ROOT / "web")))
        url = f"http://127.0.0.1:{httpd.server_port}"
        bridge.origin = url
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        print(f"奶聊网页：{url}", flush=True)
        print(f"TCP 后端：{args.tcp_host}:{args.tcp_port}；关闭本程序会停止本程序启动的服务。", flush=True)
        if args.serve:
            print("退出时请在此终端按 Ctrl+C，以便关闭后台服务。", flush=True)
        if not args.serve:
            from PySide6.QtWidgets import QMainWindow, QFileDialog
            from PySide6.QtWebEngineWidgets import QWebEngineView
            window = QMainWindow()
            window.setWindowTitle("奶聊 · SmartChat")
            window.resize(1320, 860)
            window.setMinimumSize(800, 600)
            view = QWebEngineView(window)
            window.setCentralWidget(view)

            def download(item):
                destination, _ = QFileDialog.getSaveFileName(window, "保存图片", item.downloadFileName())
                if destination:
                    path = Path(destination)
                    item.setDownloadDirectory(str(path.parent))
                    item.setDownloadFileName(path.name)
                    item.accept()
                else:
                    item.cancel()

            view.page().profile().downloadRequested.connect(download)
            view.setUrl(QUrl(url))
            window.show()
        return app.exec()
    finally:
        if bridge:
            bridge.close()
        if httpd:
            httpd.shutdown()
            httpd.server_close()
        if process:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if log:
            log.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        sys.exit(1)
