"""生成组员源码包；只打包项目文件，并重新建立无聊天记录的演示库。"""
import asyncio
from contextlib import closing
from pathlib import Path
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "课设-分发.zip"
PREFIX = "奶聊课设"
SKIP = {".venv", ".runtime", ".git", "__pycache__", ".pytest_cache"}
EXTENSIONS = {".py", ".md", ".cmd", ".html", ".css", ".js", ".png", ".txt", ".sql", ".docx"}


async def demo_database(path):
    sys.path.insert(0, str(ROOT / "smartChat"))
    from server.services.accounts import Accounts
    from server.storage.database import open_database

    with closing(open_database(path)) as db:
        accounts = Accounts(db)
        bob = await accounts.register("Bob", "123", owner=True)
        await accounts.register("Alice", "123")
        await accounts.register("Charlie", "123")
        accounts.moderate(bob, "op", "Charlie", None)
        for name in ("Bob", "Alice", "Charlie"):
            await accounts.login(name, "123")
        assert db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 3
        for table in ("messages", "attachments", "pending_deliveries", "agent_tool_calls", "agent_summaries"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def main():
    if OUTPUT.exists():
        raise FileExistsError(f"为避免覆盖已有分发包，请先将其另存或移走：{OUTPUT}")
    sources = [
        path for path in ROOT.rglob("*")
        if path.is_file()
        and not (set(path.relative_to(ROOT).parts) & SKIP)
        and (len(path.relative_to(ROOT).parts) == 1
             or path.relative_to(ROOT).parts[0] in {"前端设计", "smartChat"})
        and (path.suffix.lower() in EXTENSIONS or path.name == ".gitignore")
        and not path.name.startswith("~$")
    ]
    with tempfile.TemporaryDirectory(prefix="naiwa-package-") as temp:
        database = Path(temp) / "smartchat.db"
        asyncio.run(demo_database(database))
        with ZipFile(OUTPUT, "x", compression=ZIP_DEFLATED) as archive:
            for path in sorted(sources):
                archive.write(path, f"{PREFIX}/{path.relative_to(ROOT).as_posix()}")
            archive.write(database, f"{PREFIX}/smartChat/data/smartchat.db")
    with ZipFile(OUTPUT) as archive:
        assert archive.testzip() is None
        names = set(archive.namelist())
        assert all(not (set(Path(name).parts) & SKIP) for name in names)
        for path in ("组员必读.md", "前端设计/app.py", "前端设计/find_python.cmd",
                     "前端设计/web/assets/naiwa-wave.png", "前端设计/web/assets/naiwa-portrait.png",
                     "前端设计/web/assets/naiwa-thinking.png", "smartChat/data/smartchat.db"):
            assert f"{PREFIX}/{path}" in names, path
    print(f"已生成：{OUTPUT}\n文件数：{len(names)}；大小：{OUTPUT.stat().st_size / 1024 / 1024:.2f} MiB")


if __name__ == "__main__":
    main()
