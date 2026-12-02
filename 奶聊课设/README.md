# 计算机网络课程设计

项目包含 SmartChat TCP 聊天服务、CLI 客户端、PySide6 桌面/浏览器前端，以及课程设计报告。

## 环境

- Windows 10/11
- Python 3.10
- 前端依赖：`PySide6==6.12.0`
- CLI 与 TCP 后端仅使用 Python 标准库。WebSocket 网关可选依赖见 `smartChat/requirements.txt`；本地 Qwen Agent 的可选依赖见 `smartChat/requirements-agent.txt`。没有模型时，普通聊天仍可运行，Agent 会提示不可用。

## 快速运行

在本目录打开 PowerShell，创建并安装前端环境：

```powershell
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\前端设计\requirements.txt
```

双击 `前端设计\启动轻聊.cmd` 可启动桌面版；双击 `前端设计\浏览器模式.cmd` 可启动本地网页服务，再用浏览器打开终端显示的地址。启动脚本向上查找最近的 `.venv`，支持复用外层项目环境；找不到才使用 PATH 中的 `python`。也可通过环境变量 `SMARTCHAT_PYTHON` 指定解释器完整路径。脚本先检查所需 Qt 模块，缺失时显示错误并保留窗口。

前端默认启动 `smartChat` 后端的本地副本，首次运行从 `smartChat\data\smartchat.db` 初始化 `前端设计\.runtime\chat.db`。体验账号为 Bob、Alice、Charlie，密码均为 `123`。运行数据只保存在 `.runtime`，可删除该目录以重新从随附演示数据库初始化；请勿把 `.runtime` 中的数据库或日志分享出去。

Agent 模型不必放在 F 盘。若模型在其他位置，使用 `--agent-model` 指定目录；例如：

```powershell
python .\前端设计\app.py --local-backend --agent-model "D:\models\Qwen3-VL-4B-Instruct"
```

桌面启动器也支持 `启动轻聊.cmd --agent-model "D:\models\Qwen3-VL-4B-Instruct"`。模型权重和推理依赖不会随分发包提供，安装方式见 `smartChat/README.md`。

如需单独运行 CLI 后端，在一个 PowerShell 窗口执行：

```powershell
cd .\smartChat
python -m server.main
```

在另一个窗口运行 CLI 客户端：

```powershell
cd .\smartChat
python -m clients.cli_client --username Bob
```

更多配置、TLS 和 Agent 说明见 [smartChat/README.md](smartChat/README.md) 与 [前端设计/README.md](前端设计/README.md)。

## 打包分享

运行：

```powershell
python .\打包课设.py
```

脚本在当前目录生成 `课设-分发.zip`，保留源码、课程报告和 `smartChat\data\smartchat.db` 演示账号；自动排除 `.venv`、`.runtime`、Git 元数据、Python 缓存和已有分发包。把生成的 ZIP 发给对方即可，对方解压后按本说明安装前端依赖并启动。不要直接分享工作目录里的 `.runtime` 数据库。
