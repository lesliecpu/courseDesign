"""TCP 连接上的 UTF-8 JSON Lines，每帧一个 JSON 对象。"""

import asyncio
import json


FRAME_LIMIT = 2 * 1024 * 1024
MAX_HISTORY_MESSAGES = 1000
# 1000 条正文经过 JSON 转义后可超过 12 MB；响应另计元数据。
RESPONSE_FRAME_LIMIT = 16 * 1024 * 1024


def encode(frame: dict) -> bytes:
    return (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


async def read_frame(reader: asyncio.StreamReader) -> dict:
    line = await reader.readline()
    if not line:
        raise EOFError
    if not line.endswith(b"\n"):
        raise ValueError("协议帧缺少换行符")
    frame = json.loads(line.decode("utf-8"))
    if not isinstance(frame, dict):
        raise ValueError("协议帧必须是 JSON 对象")
    return frame
