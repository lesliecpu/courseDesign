import asyncio
import hashlib
import hmac
import secrets
import sqlite3
import time
from dataclasses import dataclass


PUBLIC_GROUP = "public"


@dataclass(frozen=True)
class User:
    user_id: int
    username: str


def name_key(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name) <= 40 or not all(
        c.isalnum() or c in "_-" for c in name
    ):
        raise ValueError("用户名须为 1 至 40 个字母、数字、下划线或短横线")
    return name.casefold()


async def password_digest(password: str, salt: bytes) -> bytes:
    if not isinstance(password, str) or not 1 <= len(password) <= 256:
        raise ValueError("密码长度须为 1 至 256 个字符")
    return await asyncio.to_thread(hashlib.pbkdf2_hmac, "sha256", password.encode(), salt, 600_000)


class Accounts:
    def __init__(self, connection: sqlite3.Connection):
        self.db = connection

    async def register(self, name: str, password: str, *, owner: bool = False) -> User:
        key = name_key(name)
        if key == "agent":
            raise ValueError("Agent 是公共群助手的保留名称")
        salt = secrets.token_bytes(16)
        digest = await password_digest(password, salt)
        with self.db:
            try:
                cursor = self.db.execute(
                    """INSERT INTO accounts(user_id, username, name_key, salt, password_hash)
                       SELECT MAX(COALESCE((SELECT MAX(user_id) FROM accounts), 0),
                                  COALESCE((SELECT MAX(user_id) FROM retired_account_ids), 0)) + 1,
                              ?, ?, ?, ?""",
                    (name, key, salt, digest),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("用户名已注册") from exc
            user = User(cursor.lastrowid, name)
            try:
                self.db.execute("INSERT INTO memberships(conversation_id, user_id, role) VALUES (?, ?, ?)",
                                (PUBLIC_GROUP, user.user_id, "owner" if owner else "member"))
            except sqlite3.IntegrityError as exc:
                raise ValueError("公共群已有群主") from exc
        return user

    async def login(self, name: str, password: str) -> User:
        row = self.db.execute("SELECT * FROM accounts WHERE name_key = ?", (name_key(name),)).fetchone()
        if row is None or not hmac.compare_digest(await password_digest(password, row["salt"]),
                                                   row["password_hash"]):
            raise ValueError("用户名或密码错误")
        # 验证密码在线程中运行；其间账号可能已被群主注销。
        if not self.db.execute("SELECT 1 FROM accounts WHERE user_id=?", (row["user_id"],)).fetchone():
            raise ValueError("用户名或密码错误")
        return User(row["user_id"], row["username"])

    def unregister(self, actor: User, target_name: str) -> User:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            member = self.membership(actor)
            if member is None:
                raise ValueError("账号已注销")
            if name_key(target_name) != name_key(actor.username) and member["role"] != "owner":
                raise ValueError("只有群主可以注销其他账号")
            target = self.find(target_name)
            key = (target.user_id,)
            self.db.execute("INSERT INTO retired_account_ids(user_id) VALUES (?)", key)
            self.db.execute("DELETE FROM pending_deliveries WHERE recipient_id=?", key)
            self.db.execute("DELETE FROM memberships WHERE user_id=?", key)
            self.db.execute("UPDATE messages SET sender_id=NULL WHERE sender_id=?", key)
            self.db.execute("DELETE FROM accounts WHERE user_id=?", key)
        return target

    def find(self, name: str) -> User:
        row = self.db.execute("SELECT user_id, username FROM accounts WHERE name_key = ?",
                              (name_key(name),)).fetchone()
        if row is None:
            raise ValueError("找不到该账号")
        return User(row["user_id"], row["username"])

    def membership(self, user: User) -> sqlite3.Row:
        return self.db.execute("SELECT role, muted_until FROM memberships WHERE conversation_id=? AND user_id=?",
                               (PUBLIC_GROUP, user.user_id)).fetchone()

    def check_speaking(self, user: User):
        until = self.membership(user)["muted_until"]
        if until is not None and (until == 0 or until > time.time()):
            raise ValueError("你已被禁言，暂时不能在公共群发言")

    def moderate(self, actor: User, action: str, name: str, seconds: int | None) -> User:
        role = self.membership(actor)["role"]
        if role == "member" or (action == "deop" and role != "owner"):
            raise ValueError("权限不足")
        target = self.find(name)
        target_role = self.membership(target)["role"]
        if target_role == "owner" or (role == "admin" and target_role == "admin"):
            raise ValueError("权限不足，无法对该成员执行此操作")
        params = (PUBLIC_GROUP, target.user_id)
        with self.db:
            if action in ("op", "deop"):
                expected = "member" if action == "op" else "admin"
                if target_role != expected:
                    raise ValueError("成员当前角色不适用此操作")
                new_role = "admin" if action == "op" else "member"
                self.db.execute("UPDATE memberships SET role=? WHERE conversation_id=? AND user_id=?",
                                (new_role, *params))
            else:
                until = None
                if action == "mute":
                    if seconds is not None and (type(seconds) is not int or not 1 <= seconds <= 2_147_483_647):
                        raise ValueError("禁言时长须为正整数秒，最长 2147483647 秒")
                    until = 0 if seconds is None else time.time() + seconds
                self.db.execute("UPDATE memberships SET muted_until=? WHERE conversation_id=? AND user_id=?",
                                (until, *params))
        return target
