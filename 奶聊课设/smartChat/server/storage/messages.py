import json
import sqlite3


def wire_record(record: dict) -> dict:
    if record["content_type"] == "image" and not record.get("recalled_at"):
        record["attachment_id"] = record["message_id"]
    return record


class MessageStore:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def save(self, record: dict, summary_range: tuple[int, int] | None = None,
             recipient_id: int | None = None, image: bytes | None = None) -> dict:
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO messages (conversation_id, sender, sender_id, recipient, content_type, body, timestamp)
                   VALUES (:conversation_id, :sender, :sender_id, :recipient, :content_type, :body, :timestamp)""",
                record,
            )
            message_id = cursor.lastrowid
            if image is not None:
                self.connection.execute("INSERT INTO attachments VALUES (?, ?)", (message_id, image))
            if recipient_id is not None:
                self.connection.execute("INSERT INTO pending_deliveries VALUES (?, ?)", (recipient_id, message_id))
            else:
                # 固定发送时的成员集合；后来注册的账号通过历史查询读取旧消息。
                self.connection.execute(
                    """INSERT INTO pending_deliveries(recipient_id, message_id)
                       SELECT user_id, ? FROM memberships WHERE conversation_id=? AND user_id IS NOT ?""",
                    (message_id, record["conversation_id"], record["sender_id"]),
                )
            if summary_range:
                first, last = summary_range
                if self.summary_cursor(record["conversation_id"]) >= first:
                    raise ValueError("该范围已总结")
                self.connection.execute("INSERT INTO agent_summaries VALUES (?, ?, ?, ?)",
                                        (message_id, record["conversation_id"], first, last))
        return wire_record({"message_id": message_id, **record})

    def download(self, attachment_id: int, user_id: int, group: str) -> bytes:
        row = self.connection.execute(
            """SELECT a.data FROM attachments a JOIN messages m ON m.message_id=a.attachment_id
               WHERE a.attachment_id=? AND m.recalled_at IS NULL
               AND (m.conversation_id=? OR m.conversation_id LIKE ? OR m.conversation_id LIKE ?)""",
            (attachment_id, group, f"dm:{user_id}:%", f"dm:%:{user_id}"),
        ).fetchone()
        if row is None:
            raise ValueError("附件不可用")
        return row[0]

    def delivery_cutoff(self, user_id: int) -> int:
        return self.connection.execute(
            "SELECT COALESCE(MAX(message_id),0) FROM pending_deliveries WHERE recipient_id=?", (user_id,)
        ).fetchone()[0]

    def pending_deliveries(self, user_id: int, after: int, through: int) -> list[dict]:
        rows = self.connection.execute(
            """SELECT m.* FROM pending_deliveries d JOIN messages m USING(message_id)
               WHERE d.recipient_id=? AND d.message_id>? AND d.message_id<=?
               ORDER BY d.message_id LIMIT 64""", (user_id, after, through),
        )
        return [wire_record(dict(row)) for row in rows]

    def acknowledge(self, user_id: int, message_id: int):
        with self.connection:
            self.connection.execute("DELETE FROM pending_deliveries WHERE recipient_id=? AND message_id=?",
                                    (user_id, message_id))

    def summary_cursor(self, conversation_id: str) -> int:
        return self.connection.execute(
            "SELECT COALESCE(MAX(last_source_id), 0) FROM agent_summaries WHERE conversation_id=?",
            (conversation_id,),
        ).fetchone()[0]

    def recall(self, message_id: int, user_id: int) -> tuple[str, bool]:
        with self.connection:
            updated = self.connection.execute(
                """UPDATE messages SET recalled_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                   body='[已撤回]' WHERE message_id=? AND sender_id=? AND recalled_at IS NULL""",
                (message_id, user_id),
            ).rowcount
            row = self.connection.execute(
                "SELECT conversation_id FROM messages WHERE message_id=? AND sender_id=?",
                (message_id, user_id),
            ).fetchone()
            if row is None:
                raise ValueError("只能撤回自己账号发送的消息")
            if updated:
                self.connection.execute("DELETE FROM attachments WHERE attachment_id=?", (message_id,))
        return row["conversation_id"], bool(updated)

    def is_recalled(self, message_id: int) -> bool:
        return bool(self.connection.execute(
            "SELECT recalled_at FROM messages WHERE message_id=?", (message_id,)
        ).fetchone()[0])

    def agent_history(self, conversation_id: str, before: int, limit: int) -> list[dict]:
        # Filter before LIMIT so "20 messages" means 20 human text messages.
        rows = self.connection.execute(
            """SELECT message_id, sender, body FROM messages WHERE conversation_id=? AND message_id < ? AND recalled_at IS NULL
               AND content_type='text'
               ORDER BY message_id DESC LIMIT ?""", (conversation_id, before, limit)
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def search(self, conversation_id: str, keyword: str, limit: int, before: int | None = None,
               *, human_text_only: bool = False) -> list[dict]:
        rows = self.connection.execute(
            """SELECT message_id, conversation_id, sender, sender_id, recipient, content_type, body, timestamp
               FROM messages WHERE conversation_id = ? AND recalled_at IS NULL AND instr(body, ?) > 0
               AND (? = 0 OR content_type='text')
               AND (? IS NULL OR message_id < ?) ORDER BY message_id DESC LIMIT ?""",
            (conversation_id, keyword, human_text_only, before, before, limit),
        ).fetchall()
        return [wire_record(dict(row)) for row in reversed(rows)]

    def log_tool_call(self, tool: str, conversation: str, trigger: int | None, params: dict,
                      hits: list[int], used: list[int], elapsed_ms: float, error: str | None) -> int:
        with self.connection:
            cursor = self.connection.execute(
                """INSERT INTO agent_tool_calls(tool, conversation_id, trigger_message_id, params,
                   hit_ids, context_ids, elapsed_ms, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (tool, conversation, trigger, json.dumps(params, ensure_ascii=False), json.dumps(hits),
                 json.dumps(used), elapsed_ms, error),
            )
        return cursor.lastrowid

    def pending_summary(self, conversation_id: str, after: int, limit: int) -> list[dict]:
        rows = self.connection.execute(
            """SELECT message_id, sender, body FROM messages
               WHERE conversation_id=? AND message_id > ? AND content_type='text' AND recalled_at IS NULL
               ORDER BY message_id LIMIT ?""",
            (conversation_id, after, limit),
        ).fetchall()
        return [dict(row) for row in rows]

    def recent(self, conversation_id: str, limit: int) -> list[dict]:
        rows = self.connection.execute(
            """SELECT message_id, conversation_id, sender, sender_id, recipient, content_type, body, timestamp, recalled_at
               FROM messages WHERE conversation_id = ?
               ORDER BY message_id DESC LIMIT ?""",
            (conversation_id, limit),
        ).fetchall()
        return [wire_record(dict(row)) for row in reversed(rows)]
