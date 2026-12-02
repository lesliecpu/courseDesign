import sqlite3
from pathlib import Path


def open_database(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    connection.executescript(schema)
    # 旧版记录的发送者只有显示名，不能归属到后来注册的同名账号。
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(messages)")}
        if "sender_id" not in columns:
            connection.execute("ALTER TABLE messages ADD COLUMN sender_id INTEGER REFERENCES accounts(user_id)")
        if "recipient" not in columns:
            connection.execute("ALTER TABLE messages ADD COLUMN recipient TEXT")
        if "recalled_at" not in columns:
            connection.execute("ALTER TABLE messages ADD COLUMN recalled_at TEXT")
    return connection
