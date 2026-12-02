from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from server.storage.messages import MessageStore
from server.services.accounts import Accounts, PUBLIC_GROUP, User
from shared.protocol import MAX_HISTORY_MESSAGES


def conversation_for(sender: User, peer: User | None) -> str:
    if peer is None:
        return PUBLIC_GROUP
    if sender == peer:
        raise ValueError("请选择另一位私聊成员")
    first, second = sorted((sender.user_id, peer.user_id))
    return f"dm:{first}:{second}"


class ChatService:
    def __init__(self, store: MessageStore, accounts: Accounts,
                 broadcast: Callable[[dict, set[int] | None], Awaitable[None]]):
        self.store = store
        self.accounts = accounts
        self.broadcast = broadcast

    async def publish(self, sender: User, body: str, peer: User | None = None, *, image: bytes | None = None) -> dict:
        conversation_id = conversation_for(sender, peer)
        if peer is None:
            self.accounts.check_speaking(sender)
        return await self._publish(conversation_id, sender.username, sender.user_id, body, peer,
                                   content_type="image" if image is not None else "text", image=image)

    async def publish_agent(self, body: str, summary_range: tuple[int, int] | None = None) -> dict:
        return await self._publish(PUBLIC_GROUP, "Agent", None, body, None,
                                   "agent_summary" if summary_range else "agent_text", summary_range)

    async def _publish(self, conversation_id: str, name: str, sender_id: int | None, body: str,
                       peer: User | None, content_type: str = "text",
                       summary_range: tuple[int, int] | None = None, image: bytes | None = None) -> dict:
        if not isinstance(body, str) or not body.strip() or len(body) > 2000:
            raise ValueError("正文须为 1 至 2000 个字符且不能全为空白")
        body.encode("utf-8")
        record = self.store.save({
            "conversation_id": conversation_id,
            "sender": name,
            "sender_id": sender_id,
            "recipient": peer.username if peer else None,
            "content_type": content_type,
            "body": body,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        }, summary_range, recipient_id=peer.user_id if peer else None, image=image)
        await self.broadcast(record, {sender_id, peer.user_id} if peer else None)
        return record

    def recent(self, user: User, limit: int, peer: User | None = None) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= MAX_HISTORY_MESSAGES:
            raise ValueError(f"历史条数须为 1 至 {MAX_HISTORY_MESSAGES} 的整数")
        return self.store.recent(conversation_for(user, peer), limit)

    def search(self, user: User, keyword: str, limit: int, peer: User | None = None) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("搜索条数须为 1 至 100 的整数")
        if not isinstance(keyword, str) or not 1 <= len(keyword.strip()) <= 2000:
            raise ValueError("请输入 1 至 2000 个字符的关键词")
        return self.store.search(conversation_for(user, peer), keyword.strip(), limit)
