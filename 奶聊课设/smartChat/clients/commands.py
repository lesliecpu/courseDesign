"""将终端的一行输入转换为本地操作或协议请求。"""

import re

from shared.protocol import MAX_HISTORY_MESSAGES


EMOJI = {
    ":smile:": "😄", ":laugh:": "😂", ":wink:": "😉", ":grin:": "😁",
    ":heart:": "❤️", ":thumbsup:": "👍", ":clap:": "👏", ":ok:": "👌",
    ":cry:": "😢", ":angry:": "😠", ":surprise:": "😮", ":thinking:": "🤔",
    ":wave:": "👋", ":fire:": "🔥", ":sleep:": "😴", ":cool:": "😎",
    ":tada:": "🎉",
}


def expand_emoji(text: str) -> str:
    return re.sub(r":[a-z]+:", lambda m: EMOJI.get(m[0], m[0]), text)


COMMANDS = {
    "help": "/help",
    "recall": "/recall 消息ID",
    "ping": "/ping",
    "image": "/image 文件路径",
    "dmimage": "/dmimage 用户 文件路径",
    "download": "/download 附件ID 保存路径",
    "history": "/history [条数]",
    "search": "/search 关键词",
    "dmsearch": "/dmsearch 用户 关键词",
    "msg": "/msg 用户 正文",
    "dmhistory": "/dmhistory 用户 [条数]",
    "online": "/online",
    "mute": "/mute 用户 [10m]",
    "unmute": "/unmute 用户",
    "op": "/op 用户",
    "deop": "/deop 用户",
    "quit": "/quit",
    "unregister": "/unregister",
}


def help_text(role: str) -> str:
    names = ["help", "history", "search", "msg", "dmhistory", "dmsearch", "recall", "ping", "online", "quit"]
    if role in ("admin", "owner"):
        names.extend(("mute", "unmute", "op"))
    names.extend(("image", "dmimage", "download"))
    if role == "owner":
        names.append("deop")
    deletion = "/unregister [用户名]" if role == "owner" else "/unregister"
    return ("可用指令：" + "，".join(COMMANDS[name] for name in names) + "，" + deletion
            + "。公共群输入 @Agent 问题 可呼叫助手。发送以 / 开头的文本请用 //。")


def parse_line(line: str) -> tuple[str, dict]:
    if not line.strip():
        return "skip", {}
    if not line.startswith("/"):
        if line.lstrip().startswith("/"):
            raise ValueError("指令须从行首输入")
        return "send", {"body": expand_emoji(line)}
    if line.startswith("//"):
        return "send", {"body": line[1:]}
    parts = line[1:].split(maxsplit=1)
    if not parts or parts[0] not in COMMANDS or line[1].isspace():
        raise ValueError("未知指令，输入 /help 查看用法")
    name = parts[0]
    rest = parts[1] if len(parts) > 1 else ""
    args = rest.split()
    usage = "用法：" + COMMANDS[name]
    if name == "unregister":
        if len(args) > 1:
            raise ValueError("用法：/unregister 或 /unregister 用户名（群主）")
        return name, {"target": args[0]} if args else {}
    if name in ("image", "dmimage", "download"):
        fields = {}
        if name != "image":
            parts = rest.split(maxsplit=1)
            if len(parts) != 2:
                raise ValueError(usage)
            target, rest = parts
            if name == "download":
                if not re.fullmatch(r"#?[1-9][0-9]{0,18}", target):
                    raise ValueError(usage)
                fields["attachment_id"] = int(target.lstrip("#"))
            else:
                fields["recipient"] = target
        path = rest.strip().strip('"')
        if not path:
            raise ValueError(usage)
        return ("download" if name == "download" else "image"), {**fields, "path": path}
    if name == "recall":
        if not re.fullmatch(r"#?[1-9][0-9]{0,18}", rest):
            raise ValueError(usage)
        return name, {"message_id": int(rest.lstrip("#"))}
    if name in ("search", "dmsearch"):
        fields = {}
        if name == "dmsearch":
            target_and_keyword = rest.split(maxsplit=1)
            if len(target_and_keyword) != 2:
                raise ValueError(usage)
            fields["recipient"], rest = target_and_keyword
        if not rest.strip():
            raise ValueError(usage)
        fields["keyword"] = rest.strip()
        return "search", fields
    if name in ("history", "dmhistory"):
        fields = {}
        if name == "dmhistory":
            if not args:
                raise ValueError(usage)
            fields["recipient"] = args.pop(0)
        if args:
            if len(args) != 1 or not re.fullmatch(r"[0-9]{1,4}", args[0]) or not 1 <= int(args[0]) <= MAX_HISTORY_MESSAGES:
                raise ValueError(f"{usage}（1 至 {MAX_HISTORY_MESSAGES} 条）")
            fields["limit"] = int(args[0])
        return "history", fields
    if name == "msg":
        message = rest.split(maxsplit=1)
        if len(message) != 2 or not message[1].strip():
            raise ValueError(usage)
        return "private_message", {"recipient": message[0], "body": expand_emoji(message[1])}
    if name == "mute":
        if len(args) not in (1, 2):
            raise ValueError(usage)
        fields = {"target": args[0]}
        if len(args) == 2:
            duration = re.fullmatch(r"([1-9][0-9]{0,9})([smhd])", args[1])
            if not duration:
                raise ValueError(usage + "（单位 s、m、h 或 d）")
            fields["seconds"] = int(duration[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[duration[2]]
        return name, fields
    if name in ("op", "deop", "unmute") and len(args) == 1:
        return name, {"target": args[0]}
    if name in ("quit", "help", "online", "ping") and not args:
        return name, {}
    raise ValueError(usage)
