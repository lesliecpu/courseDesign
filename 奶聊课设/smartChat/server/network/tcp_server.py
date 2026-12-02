import asyncio
import base64
import logging
import sqlite3
from pathlib import Path

from server.agent.model import LocalQwen
from server.agent.summary import GroupAgent
from server.config import DEFAULT_AGENT_MODEL

from server.services.accounts import Accounts, PUBLIC_GROUP, User
from server.services.chat_service import ChatService
from server.storage.messages import MessageStore
from shared.protocol import encode, read_frame
from shared.media import decode_image


def checked_id(value) -> int:
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError("ID 须为正整数")
    return value


class TCPServer:
    def __init__(self, store: MessageStore, accounts: Accounts,
                 agent_model: Path = DEFAULT_AGENT_MODEL, summary_interval: int = 600):
        self.members: dict[asyncio.StreamWriter, User] = {}
        self.accounts = accounts
        self.chat = ChatService(store, accounts, self.broadcast)
        self.agent = GroupAgent(self.chat, LocalQwen(agent_model), summary_interval, self.agent_notice)

    async def agent_notice(self, user_id: int, text: str):
        await self.push({"event": "agent_notice", "body": text}, {user_id})

    async def push(self, event: dict, audience: set[int] | None):
        payload = encode({"type": "event", **event})
        recipients = [writer for writer, user in self.members.items()
                      if audience is None or user.user_id in audience]
        writing = []
        for writer in recipients:
            try:
                writer.write(payload)
                writing.append(writer)
            except OSError:
                writer.close()
        results = await asyncio.gather(*(w.drain() for w in writing), return_exceptions=True)
        for writer, result in zip(writing, results):
            if isinstance(result, Exception):
                writer.close()

    async def presence(self, user: User, online: bool):
        await self.push({"event": "presence_changed", "user_id": user.user_id,
                         "username": user.username, "online": online}, None)

    async def broadcast(self, record: dict, audience: set[int] | None):
        await self.push({"event": "message_created", "message": record}, audience)

    async def replay(self, writer: asyncio.StreamWriter, user_id: int, through: int):
        after = 0
        while after < through:
            batch = self.chat.store.pending_deliveries(user_id, after, through)
            if not batch:
                break
            for record in batch:
                writer.write(encode({"type": "event", "event": "message_created", "replayed": True,
                                     "message": record}))
            after = batch[-1]["message_id"]
            await writer.drain()

    async def dispatch(self, frame: dict, writer: asyncio.StreamWriter) -> dict:
        action = frame.get("action")
        if action in ("register", "login"):
            if writer in self.members:
                raise ValueError("当前连接已登录")
            authenticate = self.accounts.register if action == "register" else self.accounts.login
            user = await authenticate(frame.get("username"), frame.get("password"))
            self.members[writer] = user
            return {"conversation_id": PUBLIC_GROUP, "username": user.username,
                    "user_id": user.user_id, "role": self.accounts.membership(user)["role"]}
        if writer not in self.members:
            raise ValueError("请先注册或登录")
        user = self.members[writer]
        if action == "unregister":
            target = self.accounts.unregister(user, frame.get("target", user.username))
            sessions = [w for w, member in self.members.items() if member == target]
            notice = encode({"type": "event", "event": "account_deleted", "username": target.username})
            for session in sessions:
                del self.members[session]
                if session is not writer:
                    try:
                        session.write(notice)
                    except OSError:
                        pass
                    session.close()
            if sessions:
                await self.presence(target, False)
            return {"deleted": target.username, "self_deleted": target == user}
        if action == "download":
            data = self.chat.store.download(checked_id(frame.get("attachment_id")),
                                            user.user_id, PUBLIC_GROUP)
            return {"data": base64.b64encode(data).decode("ascii")}
        if action == "ack":
            self.chat.store.acknowledge(user.user_id, checked_id(frame.get("message_id")))
            return {}
        if action == "ping":
            return {"reply": "pong"}
        if action == "recall":
            message_id = checked_id(frame.get("message_id"))
            conversation, changed = self.chat.store.recall(message_id, user.user_id)
            if changed:
                audience = None if conversation == PUBLIC_GROUP else set(map(int, conversation.split(":")[1:]))
                await self.push({"event": "message_recalled", "conversation_id": conversation,
                                 "message_id": message_id}, audience)
            return {"message_id": message_id, "changed": changed}
        if action == "role":
            return {"role": self.accounts.membership(user)["role"]}
        if action == "online":
            return {"users": sorted({member.username for member in self.members.values()})}
        if action in ("send", "private_message", "history", "search", "image"):
            if "conversation_id" in frame:
                raise ValueError("请用 recipient 指定私聊对象，公共群无需指定会话")
            if action == "send" and "recipient" in frame:
                raise ValueError("私聊须使用 private_message")
            peer = None
            if action == "private_message" or "recipient" in frame:
                peer = self.accounts.find(frame.get("recipient"))
            if action == "history":
                return {"messages": self.chat.recent(user, frame.get("limit", 20), peer)}
            if action == "search":
                return {"messages": self.chat.search(user, frame.get("keyword"), frame.get("limit", 20), peer)}
            if action == "image":
                filename = frame.get("filename")
                if (not isinstance(filename, str) or not 1 <= len(filename) <= 255
                        or not filename.isprintable() or filename != Path(filename).name
                        or "/" in filename or "\\" in filename):
                    raise ValueError("请提供有效文件名")
                record = await self.chat.publish(user, filename, peer, image=decode_image(frame.get("data")))
                return {"message_id": record["message_id"], "attachment_id": record["attachment_id"]}
            record = await self.chat.publish(user, frame.get("body"), peer)
            if peer is None:
                await self.agent.on_public_message(record)
            return {"message_id": record["message_id"]}
        if action in ("mute", "unmute", "op", "deop"):
            target = self.accounts.moderate(user, action, frame.get("target"), frame.get("seconds"))
            await self.push({"event": "moderation", "action": action, "actor": user.username,
                             "target": target.username, **dict(self.accounts.membership(target))},
                            {target.user_id})
            return {"target": target.username, "action": action}
        raise ValueError("未知操作")

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            while not writer.is_closing():
                frame = await read_frame(reader)
                request_id = frame.get("request_id")
                response = {"type": "response", "request_id": None}
                cutoff = 0
                first_login = False
                try:
                    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 128:
                        raise ValueError("request_id 须为 1 至 128 个字符")
                    request_id.encode("utf-8")
                    response["request_id"] = request_id
                    if frame.get("type") != "request":
                        raise ValueError("客户端须发送 request 帧")
                    data = await self.dispatch(frame, writer)
                    if frame.get("action") in ("login", "register"):
                        cutoff = self.chat.store.delivery_cutoff(data["user_id"])
                        first_login = list(self.members.values()).count(self.members[writer]) == 1
                    response.update(ok=True, data=data)
                except ValueError as exc:
                    response.update(ok=False, error=str(exc))
                except sqlite3.Error:
                    logging.exception("SQLite 操作失败")
                    response.update(ok=False, error="数据库操作失败")
                writer.write(encode(response))
                if response.get("ok") and frame.get("action") == "unregister" and data["self_deleted"]:
                    writer.write(encode({"type": "event", "event": "account_deleted", "username": data["deleted"]}))
                    await writer.drain()
                    break
                if first_login:
                    await self.presence(self.members[writer], True)
                if cutoff:
                    await self.replay(writer, data["user_id"], cutoff)
                await writer.drain()
        except (EOFError, ConnectionError, ValueError):
            pass
        finally:
            user = self.members.pop(writer, None)
            writer.close()
            if user is not None and user not in self.members.values():
                await self.presence(user, False)
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass
