import argparse
from pathlib import Path


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_AGENT_MODEL = Path("F:/huggingface_cac/hub/models--Qwen--Qwen3-VL-4B-Instruct")
DEFAULT_DATABASE = Path(__file__).resolve().parents[1] / "data" / "smartchat.db"


def parse_args():
    parser = argparse.ArgumentParser(description="smartChat TCP 服务端")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--tls-cert", type=Path, help="服务端 PEM 证书链")
    parser.add_argument("--tls-key", type=Path, help="服务端 PEM 私钥")
    local = parser.add_mutually_exclusive_group()
    local.add_argument("--init-owner", metavar="USERNAME", help="在本机创建公共群群主账号后退出")
    local.add_argument("--show-tool-calls", action="store_true", help="展示最近 20 次 Agent 工具调用后退出")
    parser.add_argument("--agent-model", type=Path, default=DEFAULT_AGENT_MODEL, help="本地 Qwen 模型目录")
    parser.add_argument("--summary-interval", type=int, default=600, metavar="SECONDS",
                        help="公共群自动总结周期（秒），0 表示关闭定时总结")
    config = parser.parse_args()
    if bool(config.tls_cert) != bool(config.tls_key):
        parser.error("--tls-cert 与 --tls-key 必须成对指定")
    if config.summary_interval < 0:
        parser.error("--summary-interval 须为非负整数")
    return config
