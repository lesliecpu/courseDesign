# smartChat 聊天室

Python 原生 TCP、asyncio 和 SQLite 实现的公共群与一对一私聊。聊天核心使用 Python 3.10 标准库，不需要安装第三方包。WebSocket 网关与 CLI 演示程序使用 `requirements.txt`；本地 QwenVL Agent 的可选模型依赖在 `requirements-agent.txt` 中。未安装模型依赖或未配置模型时，普通聊天仍可运行，Agent 会提示不可用。
模型目录可通过 `--agent-model` 指定，也可修改 `server/config.py` 中的默认值；模型文件不会包含在课设分发包中。使用 CUDA 时，先按目标电脑的 CUDA 环境安装匹配的 PyTorch，再安装 Agent 依赖。
当前数据库中已有若干聊天记录和三个用户：普通用户Alice、管理员Charlie、群主Bob；密码都是123。

## 启动与账号

在每个 PowerShell 窗口先进入解压后的 `smartChat` 目录。普通聊天不需要安装依赖；若使用 WebSocket 网关，再执行 `python -m pip install -r requirements.txt`。
首次部署时，先在服务端电脑创建公共群群主。输入密码后程序退出，再启动服务端。

```powershell
python -m server.main --init-owner Bob  （当前已有群主Bob，可跳过这一行）
python -m server.main
```

每个数据库只可初始化一个群主。请在开放注册前选择一个未注册的名字。普通注册始终创建成员账号。密码以随机盐和 PBKDF2-HMAC-SHA256 派生值保存。默认监听使用明文 TCP，跨机传输账号和聊天内容时可按下面的命令启用 TLS。

在不同客户端窗口分别登录 Bob、注册 Alice 和 Charlie。交互终端输入的密码不会回显。

```powershell
python -m clients.cli_client --username Bob
python -m clients.cli_client --register --username Alice
python -m clients.cli_client --register --username Charlie
```

##### 注册成功即登录。以后省略 `--register`，用相同账号和密码登录。
用户名支持 1–40 个字母、数字、下划线或短横线，匹配时忽略大小写。

默认监听 `127.0.0.1:8765`，数据库位于服务端的 `data/smartchat.db`，启动时打印实际位置。可用 `--database` 指定其他数据库文件，初始化群主与启动服务端应指向同一个库。旧版公共群记录保留原 ID 和显示名，旧消息的 `sender_id` 为空。局域网演示时，用 `--host` 绑定服务端网卡 IP，其他电脑用客户端的 `--host` 连接该 IP，端口可用 `--port` 指定。

## 聊天与指令

普通文本和表情直接回车发送到公共群。以 `/` 开头的行会解析成指令，未知指令或参数错误只提示本人。`//hello` 会将字面文本 `/hello` 发送到公共群。

| 输入 | 可用角色 | 行为 |
| --- | --- | --- |
| `/help`、`/online`、`/quit` | 所有人 | 查看当前角色的指令、在线名单或退出 |
| `/unregister` | 所有已登录用户 | 立即删除自己的账号，并结束该账号的全部连接 |
| `/unregister 用户名` | 群主 | 删除指定账号，在线和离线用户均适用 |
| `/ping` | 所有人 | 显示一次应用层请求往返的毫秒数 |
| `/recall #42` | 发送者 | 撤回本人消息，也可输入 `/recall 42` |
| `/image 文件路径`、`/dmimage 用户名 文件路径` | 所有人 | 发送公共群或私聊图片；PNG、JPEG、GIF、WebP，每张最多 1 MiB |
| `/download 42 保存路径` | 原会话成员 | 按附件 ID 下载到新文件，路径可含空格 |
| `/history [条数]` | 所有人 | 查公共群最近消息，从旧到新显示，默认 20 条，可查 1–1000 条 |
| `/msg Bob hi there` | 所有人 | 给已注册的 Bob 发私聊，保留正文内的空格，双方在线连接均可看到 |
| `/dmhistory Bob [条数]` | 所有人 | 查自己与 Bob 的私聊，条数规则同公共群；对方离线时的私聊也可在登录后查询 |
| `/search 关键词` | 所有人 | 按原文子串搜索公共群，区分大小写；显示最近 20 条命中，从旧到新排列 |
| `/dmsearch Bob 关键词` | 所有人 | 仅搜索本人和 Bob 的私聊，关键词支持空格、中文和表情 |
| `/mute 用户名`、`/mute 用户名 10m` | 管理员、群主 | 在公共群禁言至手动解除，或指定时长，支持 s、m、h、d |
| `/unmute 用户名` | 管理员、群主 | 解除禁言 |
| `/op 用户名` | 管理员、群主 | 将普通成员提升为公共群管理员 |
| `/deop 用户名` | 群主 | 将管理员降为普通成员 |

管理员只能管理普通成员。群主可管理普通成员和管理员，群主身份受保护。被禁言者仍可接收群消息、查历史及私聊。角色和禁言期限持久保存，权限变更对已登录连接立即生效。在线目标收到管理通知。

注销会删除账号凭据、群成员权限和该账号待收的消息。已发送的消息保留原显示名。同名重新注册会获得新的账号 ID，无法继承旧私聊或私聊附件。群主可注销自己；之后由服务端操作者通过 `--init-owner 新用户名` 建立新群主。网页端使用 `unregister` 请求，可选字段 `target` 指定用户名；被注销账号的连接收到 `account_deleted` 事件后退出。

公共群文本和 `/msg` 私聊正文都支持以下表情短码，可直接连写，例如 `:wave::smile:` 会显示为 👋😄。以 `//` 开头的输入按字面发送。

| 短码 | 表情 | 短码 | 表情 |
| --- | --- | --- | --- |
| `:smile:` | 😄 | `:laugh:` | 😂 |
| `:wink:` | 😉 | `:grin:` | 😁 |
| `:heart:` | ❤️ | `:thumbsup:` | 👍 |
| `:clap:` | 👏 | `:ok:` | 👌 |
| `:cry:` | 😢 | `:angry:` | 😠 |
| `:surprise:` | 😮 | `:thinking:` | 🤔 |
| `:wave:` | 👋 | `:fire:` | 🔥 |
| `:sleep:` | 😴 | `:cool:` | 😎 |
| `:tada:` | 🎉 | | |

## 与 Agent 聊天及定时总结

在公共群发送一条背景消息，再另起一行呼叫助手。例如：

```text
周五读书会在三楼，Bob 负责签到。
@Agent 读书会在哪里？谁负责签到？
@Agent 总结最近 10 条聊天记录
@Agent 查一下之前关于读书会的安排
@Agent 提取待办
```

行首的 `@Agent` 忽略大小写。回复带有 `[AI] Agent` 标识，群内所有人可见，也可通过 `/history` 回看。普通聊天和私聊在模型加载和生成期间可继续进行。私聊里的提及不会触发助手，助手只查询公共群。手动提问默认取提问前最近 20 条记录，可指定“最近 N 条”（最多 100 条），并按上下文预算保留完整消息。

默认每 600 秒检查一次新群消息。演示时可以将周期改为 30 秒：

```powershell
python -m server.main --summary-interval 30
```

每次从上次已发布摘要的位置取最早一批待总结的人类消息（最多 20 条，文本预算约 8000 字符）。首次运行从已有公共群历史开始，没有新增内容就跳过。摘要和所覆盖的消息 ID 范围在同一 SQLite 事务中提交；重启后继续下一批。手动总结不改变定时进度。`--summary-interval 0` 可只保留手动对话。

提取待办时，模型逐项标注状态、负责人、期限和来源消息 ID。服务端仅展示待执行的事项，并核对来源 ID 属于本次公共群上下文；缺失的负责人或期限显示“未指定”。

默认模型路径是开发机本地路径，不会随压缩包提供。对方需先安装 `requirements-agent.txt` 中的依赖、准备兼容的本地 Qwen3-VL 模型，再用 `--agent-model` 指定模型目录。服务端按设备可用资源加载；首次回复包含加载时间。推理失败时，提问者收到提示，定时任务保留进度到下一周期重试。

## 协议与入口

### 浏览器 WebSocket 网关

先启动 TCP 服务端 `python -m server.main`，另开终端启动网关。网关依赖 `websockets==15.0.1`，可用 `python -m pip install -r requirements.txt` 安装。

```powershell
python -m server.network.ws_gateway
```

浏览器连接 `ws://127.0.0.1:8766/`，CLI 连接 TCP 端口 8765。每条 WebSocket 文本消息承载一个 JSON 对象，每个浏览器连接对应一个独立的 TCP 会话。登录、请求响应、事件和权限与 TCP 协议一致。用 `--host`、`--port` 配置网关监听地址，用 `--tcp-host`、`--tcp-port` 配置上游地址。

| 网页端操作 | 请求与处理 |
| --- | --- |
| 登录 | 连接成功后发送 `ws.send(JSON.stringify({type:"request",request_id:"1",action:"login",username,password}))`。按请求 ID 接收响应并保存 `data.user_id`。 |
| 群聊、私聊 | 群聊用 `send` 和 `body`，私聊用 `private_message` 并带 `recipient`。从 `message_created` 事件展示消息。 |
| 确认送达 | 实时与补发消息都按 `message_id` 去重。展示后，若 `sender_id` 不等于登录账号 ID，发送 `ack` 和原 `message_id`；重复收到的消息也要确认。 |
| 图片 | 发送 `image`、`filename` 及纯 Base64 的 `data`，私发时加 `recipient`。接收方用 `download` 和 `attachment_id` 取回原图。 |
| 历史 | `history` 的 `limit` 为 1–1000，默认 20；私聊加 `recipient`。请求帧上限 2 MiB，客户端应能接收 16 MiB 的响应帧。 |

HTTPS 网页使用 WSS。网关参数 `--tls-cert` 和 `--tls-key` 指定浏览器信任的证书及私钥。上游 TCP 服务启用 TLS 时，另加 `--tcp-ca` 并使用与证书匹配的 `--tcp-host`。[WebSocket 库文档](https://websockets.readthedocs.io/en/15.0.1/reference/asyncio/server.html)


## 使用 TLS

在项目根目录运行以下命令。把服务端证书链和私钥放在服务端；将签发证书的 CA 公共证书提供给客户端。两个命令在不同窗口运行。

```powershell
python -m server.main --tls-cert data/tls/server.pem --tls-key data/tls/server.key
python -m clients.cli_client --host localhost --tls-ca data/tls/ca.pem --username Alice
```

首次实验可在一个新建的空目录 `data/tls` 内运行下面的 PowerShell 命令生成本机测试证书。局域网演示时，将扩展文件的 IP 改成服务端局域网地址再签发，并用该地址启动监听和连接。只将 `ca.pem` 分发给客户端。

```powershell
$openssl = Join-Path $env:CONDA_PREFIX 'Library/bin/openssl.exe'
"[req]`ndistinguished_name=dn`n[dn]" | Set-Content -Encoding ascii req.cnf
& $openssl req -config req.cnf -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.pem -days 30 -subj /CN=SmartChat-Demo-CA -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
& $openssl req -config req.cnf -new -newkey rsa:2048 -nodes -keyout server.key -out server.csr -subj /CN=localhost
"subjectAltName=DNS:localhost,IP:127.0.0.1`nextendedKeyUsage=serverAuth`nbasicConstraints=CA:FALSE" | Set-Content -Encoding ascii server.ext
& $openssl x509 -req -in server.csr -CA ca.pem -CAkey ca.key -CAcreateserial -days 30 -extfile server.ext -out server.pem
```

### TCP 消息示例

TCP 每帧一个 UTF-8 JSON 对象，以 LF 结尾。初次连接使用 `register` 或 `login`，成功后自动进入公共群。以下是登录请求与服务端响应的示例。

```jsonl
{"type":"request","request_id":"a1","action":"login","username":"Alice","password":"示例密码"}
{"type":"response","request_id":"a1","ok":true,"data":{"conversation_id":"public","username":"Alice","user_id":2,"role":"member"}}
```

发送私聊后，服务端先向双方推送已保存的消息，再向发起者确认。账号 ID、消息 ID 和时间戳为示例值。

```jsonl
{"type":"request","request_id":"a2","action":"private_message","recipient":"Bob","body":"你好 👋"}
{"type":"event","event":"message_created","message":{"message_id":42,"conversation_id":"dm:1:2","sender":"Alice","sender_id":2,"recipient":"Bob","content_type":"text","body":"你好 👋","timestamp":"2026-11-24T07:30:00.000+00:00"}}
{"type":"response","request_id":"a2","ok":true,"data":{"message_id":42}}
```

公屏发言使用 `send` 和 `body`。`history` 可带 `limit`，带 `recipient` 时查询本人与该账号的私聊。服务端根据认证连接计算会话 ID。当前角色通过 `role` 查询，在线名单通过 `online` 查询。管理请求使用 `target`，限时禁言可加整数 `seconds`。权限不足会得到与请求 ID 对应的 `ok: false` 响应。

| 入口 | 职责 |
| --- | --- |
| `clients/commands.py`、`clients/cli_client.py` | 解析指令、登录、展示响应与推送 |
| `shared/protocol.py`、`server/network/tcp_server.py` | 分帧、请求分发、会话与事件投递 |
| `server/services/accounts.py`、`server/services/chat_service.py` | 账号、公共群权限、私聊会话和发布流程 |
| `server/storage/` | SQLite 初始化、旧记录兼容、消息存取 |

新客户端可沿用相同的请求与响应格式。在已登录连接上，`recall` 携带 `message_id`，首次成功后向原会话推送 `message_recalled`；`ping` 返回 `{"reply":"pong"}`。私聊收件端展示 `message_created` 后发送 `ack` 和原 `message_id`，登录补发的事件额外带 `replayed: true`。账号上线、离线推送 `presence_changed`，包含 `user_id`、`username`、`online`。

`image` 请求携带 `filename` 和 Base64 字符串 `data`，通过可选的 `recipient` 指定私聊收件人；成功后事件和历史都提供 `attachment_id`。`download` 请求携带该 ID，通过成功响应的 `data` 获取 Base64 字符串。

## 扩展功能

| 功能 | 当前进度 | 后续入口 |
| --- | --- | --- |
| 聊天记录 | 公共群与私聊持久化，单次可查最近 1000 条，支持按会话关键词搜索 | 已覆盖当前范围 |
| 表情或图片 | Unicode、CLI 短码及群聊/私聊图片上传下载 | 桌面端和网页端接入图片预览 |
| 离线消息 | 公共群与私聊均按账号登记，重登补发，ACK 后清除 | 已覆盖当前范围 |
| 禁言管理 | 公共群已支持禁言、到期、解除与角色权限 | 已覆盖当前范围 |
| TLS | 可选 TLS，验证 CA 和主机名 | 新客户端复用证书配置 |
| 消息撤回 | 按账号撤回，原会话收到通知，历史保留占位 | 图形界面可在原位置更新 |
| RTT | CLI 应用层 PING/PONG，单调时钟计时 | 图形界面展示 |
| Agent 定时总结 | 公共群本地 Qwen 推理、周期触发、摘要发布与覆盖进度持久化 | 已覆盖当前范围 |


## 三客户端演示

1. Alice、Bob、Charlie 登录，执行 `/online`。Alice 在公屏发中文表情，三人都收到。
2. Alice 输入 `/msg Bob hi there`。Alice 和 Bob 收到标记为私聊的消息，Charlie 的公共历史和他与 Bob 的私聊历史均不包含这句话。
3. Alice 尝试 `/mute Charlie` 收到权限不足。Bob 执行 `/op Alice` 后，Alice 的 `/help` 增加管理指令，随后她可以执行 `/mute Charlie 10m`。Charlie 发公屏消息会失败，仍可私聊。
4. 重启服务端并重新登录，检查私聊历史、角色和有效禁言；执行 `/unmute Charlie` 恢复发言。Bob 可以用 `/deop Alice` 收回管理员权限。

首次登录、最后一个连接断开时，其他用户能看到账号上下线提示。

**离线与撤回**　让 Bob 退出，再让 Alice 发群消息和私聊并撤回其中一条。Bob 重登后按原 ID 顺序收到尚未确认的消息，撤回项显示占位。公共群按发送时的群成员登记收件人，发送者除外；图片、Agent 回复与定时摘要也会补发。升级前的公共群消息和注册前的历史仍可主动查询。CLI 展示消息后发送 ACK，任一收件账号的连接确认即算该账号送达。在显示和 ACK 之间断线，再次登录可能收到同一 ID。历史、搜索和后续 Agent 读取均反映撤回状态。已经显示的内容、已生成的摘要及正在执行的推理不会追溯改写。旧版无发送者账号 ID 的消息无法按同名账号认领。

**图片**　CLI 显示文件名与附件 ID。使用 `/dmimage Bob C:\Pictures\demo.png` 发送，使用 `/download 42 C:\Pictures\copy.png` 下载到尚不存在的文件。图片字节单独存于服务端 SQLite，离线补发和历史查询只发送消息元数据。撤回后附件不能再下载。

### 复现搜索与工具调用记录

1. Alice 输入 `/msg Bob 读书会私聊暗号是银杉`，Bob 在公共群发送 `读书会周五下午三点在青竹厅举行`。
2. Charlie 执行 `/search 读书会` 查看公开安排；Alice 执行 `/dmsearch Bob 读书会` 查看私聊。Charlie 执行同一条私聊指令只会查询他自己与 Bob 的会话。
3. Charlie 输入 `@Agent 查一下之前关于读书会的安排`。也可以用 `@Agent 搜索 “读书会”` 明确指定关键词。助手搜索提问之前的公共群记录；没有命中时会直接说明。
4. 服务端终端会显示工具名、会话和命中消息 ID。运行以下命令可查看最近 20 次调用。使用自定义数据库时，加与服务端相同的 `--database` 参数。

```powershell
python -m server.main --show-tool-calls
```

SQLite 的 `agent_tool_calls` 表保存调用时间、触发消息 ID、工具参数、查询命中的 ID、进入模型上下文的 ID、工具耗时和错误信息。两组 ID 可用于核对上下文预算裁剪。手动提问以及有新内容的定时总结都会记录实际读取操作；普通用户的搜索独立于 Agent 工具记录。重启后可用同一命令核对。

## Agent 仅使用人类文字历史

Agent 手动总结、待办提取、历史问答和搜索只读取未撤回的公共群文字消息（content_type=text），不包含 AI 回复、AI 总结或图片文件名。筛选发生在 LIMIT 之前，最近 20 条表示触发请求之前最近最多 20 条人类文字消息，实际模型上下文仍受原有 8000 字符预算限制。用户过去发送的 @Agent 指令仍属于人类消息；当前触发指令单独作为任务传入，不计入历史。

普通聊天历史和界面搜索仍保留 AI 消息。没有可用的人类文字历史时，总结直接提示“暂无可总结的人类文字发言。”。工具日志记录筛选条件及真实来源 ID。

部署时将 server/storage/messages.py 和 server/agent/summary.py 同步到实际运行后端的电脑，再重启后端。仅更新前端不会影响远程 Agent，无须修改或清空数据库。在 smartChat 目录运行 python -m unittest discover -s tests -v 可执行过滤回归测试，无需模型。
