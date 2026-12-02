CREATE TABLE IF NOT EXISTS messages (
    message_id INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    sender_id INTEGER REFERENCES accounts(user_id),
    recipient TEXT,
    recalled_at TEXT,
    content_type TEXT NOT NULL,
    body TEXT NOT NULL,
    timestamp TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS messages_conversation_id_message_id
ON messages (conversation_id, message_id);

CREATE TABLE IF NOT EXISTS attachments (
    attachment_id INTEGER PRIMARY KEY REFERENCES messages(message_id),
    data BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_deliveries (
    recipient_id INTEGER NOT NULL REFERENCES accounts(user_id),
    message_id INTEGER NOT NULL REFERENCES messages(message_id),
    PRIMARY KEY (recipient_id, message_id)
);

CREATE TABLE IF NOT EXISTS accounts (
    user_id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    salt BLOB NOT NULL,
    password_hash BLOB NOT NULL
);

-- 已注销账号只保留编号，防止新账号继承旧的 dm 会话或审计关联。
CREATE TABLE IF NOT EXISTS retired_account_ids (
    user_id INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS memberships (
    conversation_id TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES accounts(user_id),
    role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
    muted_until REAL,
    PRIMARY KEY (conversation_id, user_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS one_owner_per_group
ON memberships(conversation_id) WHERE role = 'owner';

CREATE TABLE IF NOT EXISTS agent_summaries (
    message_id INTEGER PRIMARY KEY REFERENCES messages(message_id),
    conversation_id TEXT NOT NULL,
    first_source_id INTEGER NOT NULL,
    last_source_id INTEGER NOT NULL,
    UNIQUE(conversation_id, last_source_id)
);

CREATE TABLE IF NOT EXISTS agent_tool_calls (
    call_id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    tool TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    trigger_message_id INTEGER REFERENCES messages(message_id),
    params TEXT NOT NULL,
    hit_ids TEXT NOT NULL,
    context_ids TEXT NOT NULL,
    elapsed_ms REAL NOT NULL,
    error TEXT
);
