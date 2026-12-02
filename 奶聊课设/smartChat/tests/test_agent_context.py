"""Run from smartChat: python -m unittest discover -s tests -v. No model needed."""
import asyncio
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest

from server.agent.summary import GroupAgent
from server.storage.messages import MessageStore


class HumanContextTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        schema = Path(__file__).resolve().parents[1] / "server/storage/schema.sql"
        self.db.executescript(schema.read_text(encoding="utf-8"))
        self.addCleanup(self.db.close)
        self.store = MessageStore(self.db)
        self.agent = GroupAgent(SimpleNamespace(store=self.store), None, 0, None)

    def add(self, body, kind="text", conversation="public", recalled=None):
        cur = self.db.execute(
            """INSERT INTO messages(conversation_id,sender,sender_id,content_type,body,timestamp,recalled_at)
               VALUES (?,?,?,?,?,'2026-12-01T12:00:00Z',?)""",
            (conversation, "Alice" if kind == "text" else "Agent",
             1 if kind == "text" else None, kind, body, recalled))
        return cur.lastrowid

    def test_latest_twenty_humans_and_model_input(self):
        humans = []
        for i in range(25):
            humans.append(self.add(f"人类讨论 {i}"))
            self.add(f"AI 回复 {i}", "agent_text")
            self.add(f"AI 总结 {i}", "agent_summary")
        self.add("已撤回的讨论", recalled="2026-12-01")
        self.add("私聊不能进入总结", conversation="dm:1:2")
        self.add("图片文件名.png", "image")
        trigger = self.add("@Agent 总结最近20条")
        self.add("触发后的消息")
        rows = self.agent.read_context(20, trigger)
        self.assertEqual([r["message_id"] for r in rows], humans[-20:])
        log = self.db.execute("SELECT * FROM agent_tool_calls").fetchone()
        self.assertEqual(json.loads(log["hit_ids"]), humans[-20:])
        self.assertEqual(json.loads(log["context_ids"]), humans[-20:])
        captured = []

        def generate(instruction, prompt, tokens):
            captured.append(json.loads(prompt)["群聊记录"])
            return "测试摘要"

        self.agent.model = SimpleNamespace(generate=generate)
        self.assertEqual(asyncio.run(self.agent.summarize(rows)), "测试摘要")
        self.assertEqual(captured, [rows])

    def test_agent_search_filters_before_limit_but_ui_search_keeps_ai(self):
        human = self.add("会议安排由 Alice 负责")
        ai = self.add("会议安排 AI 补充", "agent_text")
        trigger = self.add("@Agent 搜索会议安排")
        rows = self.agent.read_context(1, trigger, "会议安排")
        self.assertEqual([r["message_id"] for r in rows], [human])
        self.assertIn(ai, [r["message_id"] for r in self.store.search("public", "会议安排", 10)])
        self.assertIn(ai, [r["message_id"] for r in self.store.recent("public", 10)])

    def test_scheduled_summary_and_cursor_only_include_humans(self):
        first = self.add("第一条讨论")
        self.add("AI 回复", "agent_text")
        second = self.add("第二条讨论")
        self.add("AI 总结", "agent_summary")
        self.assertEqual([r["message_id"] for r in self.agent.read_context(20)], [first, second])
        self.assertEqual([r["message_id"] for r in self.store.pending_summary("public", first, 20)], [second])

    def test_only_ai_messages_do_not_invoke_model_for_summary(self):
        self.add("旧 AI 回复", "agent_text")
        self.add("旧 AI 总结", "agent_summary")
        trigger = self.add("@Agent 总结")
        rows = self.agent.read_context(20, trigger)
        self.assertEqual(rows, [])
        # model=None: calling the model would fail this test.
        self.assertEqual(asyncio.run(self.agent.summarize(rows)), "暂无可总结的人类文字发言。")


if __name__ == "__main__":
    unittest.main()
