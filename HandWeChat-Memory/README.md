# HandWeChat-Memory

微信群里各应用共享的会话记忆服务：按聊天保存消息与滚动摘要，统一做压缩，供
`HandWeChat-Dispatch`、`HandWeChat-LlmChat` 以及其他应用读写。

```text
                    ┌─ dispatch ── 写消息 / 读意图上下文
WeChatBot 网关 ─────┤
                    └─ llm-chat ── 读上下文
其他应用（可选） ───────────────┐
                                ▼
                 HandWeChat-Memory :8102 (HTTP + SQLite)
```

## 特性

- 唯一写入、统一读取，避免多个应用各自维护一份上下文。
- 消息按 `message_id` / `reply_id + item_id + part_index` 幂等，重复写入自动忽略。
- 压缩在后台完成，不占用网关热路径：条数或字符数超阈值、且会话静默一段时间后才压。
- 压缩失败保留原文并退避重试；只有超过硬上限才丢弃最旧消息。
- 仅使用 Python 标准库，无第三方运行时依赖。

## 目录

```text
handwechat_memory/
  __main__.py      入口
  config.py        配置加载与校验
  banner.py        启动横幅与就绪状态
  window.py        设置控制台窗口标题
  store.py         SQLite 持久化
  service.py       HTTP 路由、鉴权、参数校验
  server.py        标准库 HTTP 服务
  compressor.py    后台压缩（阈值 + 静默期）
  llm.py           OpenAI 兼容摘要客户端
  client.py        标准库客户端（其他应用直接引用）
scripts/
  import_llm_memory.py  从 LlmChat 旧版 JSON 记忆导入
tests/
config.example.json
StartServer.bat
```

## 快速开始

1. 复制配置并修改 token：

```bash
copy config.example.json config.json
```

`apps` 里每个 token 与调用方配置保持一致，例如：

```json
{"id": "dispatch", "token": "change-me-dispatch", "scopes": ["read", "write"]},
{"id": "llm-chat", "token": "change-me-llm-chat", "scopes": ["read"]}
```

2. 启动：

```bash
python -m handwechat_memory --config config.json
```

或双击 `StartServer.bat`。默认监听 `127.0.0.1:8102`，数据库
`data/memory.db`，日志 `data/logs/memory.log`。

终端启动时会打印横幅并设置窗口标题为 `HandWeChat-Memory`；重定向输出或传
`--no-banner` 时不打印横幅。

3. 检查：

```bash
curl http://127.0.0.1:8102/health
```

## 配置

| 字段 | 说明 |
| --- | --- |
| `host` | 监听地址，默认 `127.0.0.1`；跨机器部署改成 `0.0.0.0` 并加防火墙 |
| `port` | 端口，默认 `8102` |
| `db_path` | SQLite 路径，默认 `data/memory.db` |
| `log_dir` / `log_file` | 日志目录与文件名 |
| `apps` | 应用登记：`id`、`token`、`scopes`（`read` / `write` / `admin`） |
| `llm` | 摘要模型，OpenAI 兼容接口；`enable_thinking` 控制思考模式，默认 `false`，通过 `chat_template_kwargs.enable_thinking` 传给模型 |
| `compression` | 压缩策略 |

`apps` 为空时服务不校验 token，只建议本机调试使用。`admin` 权限自动包含读写。

### compression

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 是否启用后台压缩；关闭后只按硬上限不处理（也不会自动丢弃） |
| `max_messages` | `100` | 会话消息数超过该值触发压缩 |
| `max_context_chars` | `6000` | 会话消息字符数超过该值触发压缩 |
| `keep_recent` | `80` | 压缩时保留最近多少条原文 |
| `compress_batch` | `20` | 每次把多旧的多少条并入摘要 |
| `hard_max_messages` | `300` | 硬上限；超过后忽略静默期立即压缩，失败时丢弃最旧消息 |
| `summary_max_chars` | `1000` | 摘要目标字数，通过提示词约束模型输出，不做硬截断 |
| `quiet_seconds` | `60` | 最后一次写入后静默多久才开始压缩 |
| `tick_seconds` | `60` | 后台巡检间隔 |
| `retry_seconds` | `300` | 压缩失败后的重试间隔 |
| `max_rounds` | `3` | 单次巡检最多连续压缩几轮 |
| `prompt` | 内置 | 摘要系统提示词 |

## API

除 `/health` 外都要带 `Authorization: Bearer <token>`。

### 追加消息

```bash
curl -X POST http://127.0.0.1:8102/api/v1/messages \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"chat":"测试群","role":"user","content":"你好","sender":"张三",
       "message_id":"m-123","ts":"2026-12-04T10:00:00+08:00"}'
```

- `chat` 必填，服务端会去掉结尾成员数括号并做 NFKC 归一。
- `role` 为 `user` 或 `assistant`。
- 用户消息用 `message_id` 去重；机器人回复用 `reply_id + item_id + part_index` 去重。
- 机器人回复可带 `app_id`，渲染时用于标注 `[机器人:app_id]`。

### 读取上下文

```bash
curl "http://127.0.0.1:8102/api/v1/chats/%E6%B5%8B%E8%AF%95%E7%BE%A4/context?app_id=llm-chat&max_messages=20&max_chars=2000" \
  -H "Authorization: Bearer <token>"
```

响应：

```json
{
  "chat": "测试群",
  "summary": "此前对话摘要",
  "messages": [
    {"role": "user", "content": "张三：你好"},
    {"role": "assistant", "content": "[机器人:checkin] 签到成功"}
  ],
  "ids": ["m-123", "reply:r1:i1:0"],
  "count": 2
}
```

- 调用方自己的机器人回复渲染为普通 assistant，其他应用回复带 `[机器人:app_id]` 前缀。
- 连续多人发言会合并成一段 user 消息。
- `ids` 用于调用方判断当前消息是否已在上下文里。

### 其它

- `GET /api/v1/chats/{chat}`：原始快照（含摘要、时间、消息元数据）。
- `POST /api/v1/chats/{chat}/compress`：强制压缩一轮，需要 `admin`。
- `POST /api/v1/import`：整份导入（迁移用），需要 `admin`。
- `GET /health`：无需 token，返回会话数、消息数和压缩开关状态。

## 压缩策略

压缩只在服务后台线程里执行，`on_offer` 热路径永远不压缩。

1. **触发**：会话消息数超过 `max_messages`，或字符数超过 `max_context_chars`。
2. **时机**：最后一次写入后静默 `quiet_seconds` 才压，避免把连续聊的一轮切开。
3. **硬上限**：超过 `hard_max_messages` 时忽略静默期立即处理，防止突发刷屏撑爆内存。
4. **切分**：保留最近 `keep_recent` 条，把更旧的 `compress_batch` 条并入摘要；
   优先在 assistant 边界切，群聊只有用户消息时退化为按批次边界。
5. **失败**：保留原文、记录失败次数并退避 `retry_seconds`；只有超过硬上限才丢弃最旧消息。
6. **补跑**：服务启动后立即巡检一轮，之后按 `tick_seconds` 周期执行。

当前只压缩消息、不删除整个会话；长期不活跃的会话会保留「摘要 + 最近
`keep_recent` 条」，需要清理时可直接删除 SQLite 里对应的 `chats` / `messages` 记录。

## 应用接入

应用侧只需要一个标准库客户端：

```python
import sys
sys.path.insert(0, r"../HandWeChat-Memory")
from handwechat_memory.client import HttpTransport, MemoryClient

client = MemoryClient(HttpTransport("http://127.0.0.1:8102", timeout=0.5), token)
client.append_message("测试群", "user", "你好", sender="张三", message_id="m-1")
print(client.context_text("测试群", app_id="llm-chat", max_messages=8))
client.close()
```

- `HttpTransport` 遇到连接失败或超时会抛 `UnavailableError`，调用方按「记忆不可用」降级。
- 也可以设置环境变量 `HANDWECHAT_MEMORY_HOME` 指向本目录，或用 `sys.path` 引入。
- `handwechat_memory.client.LocalTransport(service)` 可在测试里同进程调用服务。

### Dispatch

- 唯一写入方：归一化后的用户消息、所有机器人 `bot_reply`。
- LLM 归一前读取最近 `context_messages` 条 / `context_chars` 字作为意图上下文。
- 热路径短超时，失败后 30 秒熔断。

### LlmChat

- 只读：按 `message_id` 取上下文和摘要，不再本地落盘、不再压缩。
- 记忆不可用时只带当前消息回复。

## 迁移旧记忆

把 `HandWeChat-LlmChat/data/memory/*.json` 导入服务：

```bash
python scripts/import_llm_memory.py --dir ../HandWeChat-LlmChat/data/memory \
  --url http://127.0.0.1:8102 --token <admin-token>
```

先加 `--dry-run` 可以只看会导入多少条。成功导入的文件会改名为 `*.json.migrated` 保留。

## 测试

```bash
python -m pytest -q
```
