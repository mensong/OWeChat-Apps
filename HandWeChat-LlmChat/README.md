# HandWeChat-LLM

把微信消息接入大模型：记录群聊和单聊的聊天上下文，只回复 `@机器人` 的消息。

## 工作方式

```text
微信 → HandWeChat → 网关(8100) → 前面的应用先处理
                               → llm-chat（本应用，最后）→ 记录收到的所有消息和机器人回复
                                                        → 命中 @ 时 consume → 异步调模型 → 网关代发回复
                               ← bot_reply（其他应用的机器人回复）→ 写入记忆
```

- 规则为 `[]`（全匹配）：群聊和单聊、@ 和未 @ 的消息都会询问本应用。
- 未 @ 的消息只写入记忆，立即返回无改动 `rewrite`，不回复、不消费。
- 含 `@饭人休闲传`（可配多个别名）的消息：先记录，再立即 `consume`，模型算完用 `send` 回复。
- 记忆按聊天分桶，默认上限 100 条；超出后把最旧的对话压缩成摘要，滚动保留。
- OCR 重复识别的消息由 `confidence < 1.0` 过滤，避免重复记录和回复。
- **限制**：排在本应用前面、并且已经 `consume` 的消息不会到达本应用，因此不会进入记忆；但其他应用的机器人回复会在发送成功后通过网关 `bot_reply` 广播，本应用会写入记忆。

## 前置条件

- Python 3.11
- HandWeChat 网关已启动，协议为 `protocol: 2`
- 本应用能访问网关：默认 `ws://192.168.228.128:8100/api/v1/gateway/ws/app`

如果本应用和网关不在同一台机器，需要在网关所在机器的 `data/gateway_config.json` 里把
`listen_host` 改成 `0.0.0.0`，并放行 8100 端口；否则保持 `127.0.0.1` 更安全。

## 一、在网关注册应用

把 `gateway_app_entry.json` 的内容加入网关配置的 `apps` 数组（注意前后逗号）。
该文件包含真实 token，已加入 `.gitignore`；模板见 `gateway_app_entry.example.json`。

```json
{
  "id": "llm-chat",
  "name": "大模型助手",
  "priority": 999999,
  "token": "与 config.json 的 gateway.token 一致",
  "timeout_ms": 800,
  "enabled": true,
  "can_rewrite": false,
  "rules": []
}
```

- `rules: []` 表示全部匹配。**如果这里写关键词规则，网关会优先使用配置里的规则，
  未 @ 的消息就不会推给本应用，也就不会进入记忆。**
- `priority: 999999` 表示排在所有应用之后；前面应用 `consume` 的消息本应用看不到。
- `token` 必须和 `config.json` 的 `gateway.token` 完全一致。
- 保存后约 2 秒热加载，不需要重启网关。

## 二、安装

**本应用需要包含 `BotReply` 的网关 SDK（2026.12.3 或更新）。**

```bash
python -m venv .venv
```

```bash
.venv\Scripts\python.exe -m pip install --force-reinstall --no-deps "D:\Work\CodexProjects\HandWeChat\dist\sdk\handwechat_gateway_sdk-<version>-py3-none-any.whl"
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

已有 `.venv` 时，直接运行 `start.bat` 会自动检测 `BotReply` 并重装最新 wheel；也可以手动执行上面的 `pip install --force-reinstall`。

运行测试需要再装 `requirements-dev.txt`：

```bash
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

## 三、配置

`config.json` 已按当前环境填好，上线前只需要补模型 key：

- 方式一：填写 `config.json` 的 `llm.api_key`；
- 方式二：设置环境变量 `LLM_API_KEY`（优先级更高）。

`config.json` 已加入 `.gitignore`，不会提交到仓库。模板见 `config.example.json`。

常用配置：

| 配置 | 说明 |
| --- | --- |
| `gateway.url` | 网关 WebSocket 地址 |
| `gateway.app_id` / `gateway.token` | 必须与网关配置一致 |
| `gateway.rules` | 省略或 `[]` 都是全部匹配 |
| `bot.names` | 机器人昵称，支持多个别名 |
| `bot.system_prompt` | 机器人人格 |
| `llm.base_url` / `llm.chat_path` / `llm.model` | OpenAI 兼容接口 |
| `llm.temperature` / `llm.max_tokens` / `llm.timeout_seconds` | 模型参数 |
| `llm.retries` / `llm.retry_backoff_seconds` | 网络错误和 5xx 的重试 |
| `memory.max_messages` | 每个聊天保留的最大消息条数，默认 100 |
| `memory.keep_recent` | 压缩时保留最近多少条原文，默认 80 |
| `memory.compress_batch` | 每次压缩多少条最旧消息，默认 20 |
| `memory.summary_max_chars` | 摘要长度上限 |
| `memory.persist` / `memory.dir` | 是否落盘、落盘目录 |
| `memory.record_bot_replies` | 是否把其他应用的机器人回复写入记忆，默认 `true` |
| `reply.max_chars` | 单条微信消息的最大字数，超出自动切分 |
| `reply.error_reply` | 模型失败时的兜底回复，设为空字符串则静默 |
| `reply.empty_mention_reply` | 只 @ 机器人但没说话时的提示 |
| `reply.mention_sender` | 回复时是否 `[@发言人]` |
| `reply.prefix` | 模型回复前缀，默认 `AI:`，置空则不加 |
| `runtime.max_concurrency` | 全局同时进行的模型请求数 |
| `runtime.min_confidence` | 低于该可信度的消息忽略，默认 1.0 |

## 四、运行

最简单的方式是双击 `start.bat`。首次运行会自动创建 `.venv`、安装 SDK wheel 和依赖；之后直接启动。
SDK wheel 会从 `..\HandWeChat\dist\sdk\` 或 `.\wheels\` 查找。已有 `.venv` 时，`start.bat` 会检查 SDK 是否包含 `BotReply`，缺失时自动重装；使用 `start.ps1` 前请先运行一次 `start.bat` 完成升级，或手动安装最新 wheel。

也可以手动执行：

```bash
.venv\Scripts\python.exe -m handwechat_llm --config config.json
```

或执行：

```powershell
powershell -ExecutionPolicy Bypass -File start.ps1
```

日志在 `data/logs/llm_app.log`，记忆文件在 `data/memory/`。

## 行为细节

### 触发与记录

- 所有聊天（群聊和单聊）的消息都会写入记忆。
- `type=time` 的时间分隔符消息直接忽略，不进记忆、不回复。
- 只有正文包含 `@饭人休闲传`、`＠饭人休闲传`、`@ 饭人休闲传` 等提及形式时才回复。
- 多个别名按最长优先匹配；命中的 @ 提及会被去掉，只用来判断是否回复。
- 只有 @ 没有正文时，回复 `reply.empty_mention_reply`。
- 消息带上发送者（`张三：内容`）；连续多人发言在喂给模型时会合并成一段 user 消息。

### 记忆与压缩

- 以 `chat_title` 为键，每个群/联系人一份记忆。
- 会话名结尾的成员数括号会去掉（只去纯数字），例如 `测试群聊（2）`、`测试群聊 (2)`、
  `测试群聊 （2）` 都归到 `测试群聊`；旧文件在启动时自动迁移。
- 每条到达本应用的消息都会先入队记录；@ 消息随后入队生成回复。
- 消息数超过 `max_messages` 时，取最旧的 `compress_batch` 条（优先以机器人回复结尾，
  群聊连续发言时退化为按批次边界切分），连同已有摘要交给模型压缩成新摘要；
  原文保留最近 `keep_recent` 条。
- 压缩失败时退化为直接丢弃最旧消息，不阻塞正常回复。
- 落盘为 `data/memory/<聊天名>-<hash>.json`，进程重启后自动恢复。
- 会话名来自网关推送的上下文；切换会话后约 2 秒内到达的消息可能仍记在上一个
  会话名下（网关 `health_poll_seconds` 默认 2 秒）。彻底解决需要在网关 offer 里
  附带会话名。
- 其他应用的机器人回复通过网关 `bot_reply` 写入记忆，显示为 `[机器人:app_id] 内容`；
  本应用自己的回复仍记录未加前缀的原始内容，不重复记录自己的 `bot_reply`。
- 纯图片回复记为 `[图片]`；文本+图片记为 `文本 [图片]`。
- `bot_reply` 在上游发送成功后才到达，按到达顺序追加，可能晚于后续用户消息。
- 如果触发某条机器人回复的用户消息已被前面的应用 `consume`，本应用只会记录机器人回复，不会记录那条用户消息。

### 回复

- 模型回复按 `reply.max_chars` 在段落/句末切分，逐条通过网关发送。
- 模型回复前加 `reply.prefix`（默认 `AI:`）以区分其他应用的消息；切分后每条都加，
  前缀字数计入 `max_chars`。`reply.error_reply` 和空 @ 提示不加前缀。
- 模型超时或报错时发送 `reply.error_reply`，本次失败不影响后续消息。
- 每个聊天一条串行队列，保证 `用户N → 机器人N → 用户N+1` 的记忆和回复顺序。
- 网关断线期间未发出的回复不会补发；重连后新消息正常处理。

## 排查

| 现象 | 排查方向 |
| --- | --- |
| 连不上网关 | 网关是否启动；跨机时 `listen_host` 是否 `0.0.0.0`；8100 是否放行 |
| 关闭码 4401 | `gateway.token` 与网关配置不一致 |
| 关闭码 4404 | 应用未注册或 `enabled: false` |
| 完全收不到 offer | 网关条目是否 `enabled`；`rules` 是否被写成了关键词；`groups` 白名单 |
| 未 @ 的消息没进记忆 | 网关配置里的 `rules` 是否仍是关键词；状态接口 `rules.mode` 应为 `all` |
| 其他机器人回复没进记忆 | 网关是否为支持 `bot_reply` 的新版本；SDK 是否包含 `BotReply`；`memory.record_bot_replies` 是否为 `true` |
| 切会话后消息记到旧会话 | 网关 `health_poll_seconds` 的轮询窗口；可调小，或让网关在 offer 里附带会话名 |
| 模型返回 401 | `llm.api_key` 未填或无效 |
| 机器人不回复 @ 消息 | 消息是否被前面应用 consume；看日志是否有 `模型调用失败` 或 `回复发送失败` |
| 重复回复 | 检查 `runtime.min_confidence`；OCR 重复消息的可信度是 0.7/0.4/0.1 |
| 偶尔被跳过 | 前面应用耗时耗尽网关 `round_deadline_ms`，可调大该值 |

## 测试

```bash
.venv\Scripts\python.exe -m pytest -q
```
