import asyncio
import logging
import sys
import ssl
from getpass import getpass
from contextlib import closing

from server.config import parse_args
from server.network.tcp_server import TCPServer
from server.storage.database import open_database
from server.storage.messages import MessageStore
from server.services.accounts import Accounts
from shared.protocol import FRAME_LIMIT


async def main():
    config = parse_args()
    with closing(open_database(config.database)) as connection:
        if config.show_tool_calls:
            rows = connection.execute("SELECT * FROM agent_tool_calls ORDER BY call_id DESC LIMIT 20").fetchall()
            if not rows:
                print("暂无 Agent 工具调用记录")
            for row in rows:
                print(f"#{row['call_id']} {row['created_at']} {row['tool']} 会话={row['conversation_id']} "
                      f"触发={row['trigger_message_id']} 参数={row['params']} 命中={row['hit_ids']} "
                      f"上下文={row['context_ids']} 耗时={row['elapsed_ms']:.2f}ms "
                      f"结果={row['error'] or '成功'}")
            return
        accounts = Accounts(connection)
        if config.init_owner:
            try:
                password = getpass("群主密码：") if sys.stdin.isatty() else input("群主密码：")
                await accounts.register(config.init_owner, password, owner=True)
            except ValueError as exc:
                raise SystemExit(str(exc)) from exc
            print("群主账号已创建，可以启动服务端。")
            return
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
        app = TCPServer(MessageStore(connection), accounts, config.agent_model, config.summary_interval)
        context = None
        if config.tls_cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(config.tls_cert, config.tls_key)
        server = await asyncio.start_server(app.handle, config.host, config.port, limit=FRAME_LIMIT, ssl=context)
        async with server:
            print(f"监听 {server.sockets[0].getsockname()}，数据库 {config.database.resolve()}，"
                  f"传输 {'TLS' if context else '明文 TCP'}", flush=True)
            worker = asyncio.create_task(app.agent.run())
            try:
                await server.serve_forever()
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
