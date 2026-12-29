# HandWeChat-LLM

把微信消息接入大模型：只回复 `@机器人` 的消息，会话上下文来自共享的
[HandWeChat-Memory](../HandWeChat-Memory/README.md)。

## 工作方式

```text
微信 → HandWeChat → 网关(8100)
                  → dispatch（链路第一个应用）→ 写入记忆服务 / 读取意图上下文
                  → 其他应用
                  → llm-chat（本应用，最后）→ 从记忆服务取上下文
                                           → 命中 @ 时 consume → 异步调模型 → 网关代发回复
                  ← bot_reply → dispatch 写入记忆服务
```

- 规则为 `[]`（全匹配）：群聊和单聊、@ 和未 @ 的消息都会询问本应用。
- 未 @ 的消息直接返回无改动 `rewrite`；消息记录由链路上更靠前的 `dispatch` 负责，
  因此被前面应用 `consume` 的消息也能进入记忆。
- 含 `@饭人休闲传`（可配多个别名）的消息：立即 `consume`，从记忆服务取最近上下文后调模型。
- 记忆按聊天分桶；压缩（阈值 + 静默期）由记忆服务后台完成，本应用不再写记忆、不压缩。
- OCR 重复识别的消息由 `confidence < 1.0` 过滤，避免重复回复。
- **降级**：记忆服务不可用时照常回复，只是没有历史上下文；连续失败后 30 秒内不再请求。

## 前置条件

- Python 3.11
- HandWeChat 网关已启动，协议为 `protocol: 2`
- HandWeChat-Memory 已启动（默认 `http://127.0.0.1:8102`）；未启动时自动降级为无记忆回复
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

**本应用不再需要 `BotReply` 回调**（机器人回复由 `dispatch` 写入记忆）；网关 SDK
建议保持最新版本。

```bash
python -m venv .venv
```

```bash
.venv\Scripts\python.exe -m pip install --force-reinstall --no-deps "D:\Work\CodexProjects\HandWeChat\dist\sdk\handwechat_gateway_sdk-<version>-py3-none-any.whl"
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

已有 `.venv` 时，直接运行 `start.bat` 会检查依赖，缺失时自动安装；也可以手动执行上面的 `pip install --force-reinstall`。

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
| `bot.persona_dir` | 人格提示词目录，默认 `personas`，每个 `.md` 文件一个人格；未配置且目录不存在时回退到 `bot.system_prompt` |
| `bot.state_file` | 当前人格的持久化文件，默认 `data/persona_state.json`（相对配置文件目录） |
| `bot.system_prompt` | 未提供人格目录时的旧版单人格提示词 |
| `llm.base_url` / `llm.chat_path` / `llm.model` | OpenAI 兼容接口 |
| `llm.temperature` / `llm.max_tokens` / `llm.timeout_seconds` | 模型参数 |
| `llm.retries` / `llm.retry_backoff_seconds` | 网络错误和 5xx 的重试 |
| `llm.enable_thinking` | 是否开启模型思考模式，默认 `false`；通过 `chat_template_kwargs.enable_thinking` 传给模型 |
| `memory.enabled` | 是否启用共享记忆，默认 `false`；`config.json` 已设为 `true` |
| `memory.base_url` / `memory.token` | 记忆服务地址与 token，需与 `HandWeChat-Memory/config.json` 的 `apps` 一致 |
| `memory.timeout_seconds` | 读取记忆的超时，默认 1.0 |
| `memory.max_messages` / `memory.max_chars` | 每次取多少条 / 多少字的上下文 |
| `memory.include_summary` | 是否注入记忆服务生成的摘要 |
| `reply.max_chars` | 单条微信消息的最大字数，超出自动切分 |
| `reply.error_reply` | 模型失败时的兜底回复，设为空字符串则静默 |
| `reply.empty_mention_reply` | 只 @ 机器人但没说话时的提示 |
| `reply.mention_sender` | 回复时是否 `[@发言人]` |
| `reply.prefix` | 模型回复前缀，默认 `AI:`，置空则不加 |
| `runtime.max_concurrency` | 全局同时进行的模型请求数 |
| `runtime.min_confidence` | 低于该可信度的消息忽略，默认 1.0 |

### 人格与切换

人格定义在 `personas/*.md`，每个文件用简单头部声明名称、简介和是否默认：

```markdown
---
name: 可爱软妹子
description: 软萌黏人的邻家妹妹，爱撒娇，也会认真陪你聊天。
default: true
---

（这里写系统提示词）
```

- `name` 必须唯一；`description` 用于列表展示；最多一个文件可以写 `default: true`，不写则按文件名排序取第一个为默认人格。
- 当前人格是**全局**的：切换后所有聊天都用新人格，并写入 `bot.state_file`（默认 `data/persona_state.json`），重启后保留；状态文件损坏或人格被删除时回退默认人格。
- 在群里发送指令，指令不调用模型，直接回复并带 `reply.prefix`，且不 @ 发言人；`@机器人` 可加可不加：
  - `机器人列表`（或 `@bot 机器人列表`）：列出全部人格与简介，标注当前人格。
  - `切换机器人-人格名`（或 `@bot 切换机器人-人格名`）：切换全局人格；分隔符支持 `-`、`－`、`—`、`：`、空格或直接连写，名称两侧的引号可省略。人格不存在时回复可选列表。
  - 不加 @ 时必须是整条消息完全匹配指令，普通聊天不会触发。
- 内置人格：`微信群AI助手`（默认）、`可爱软妹子`、`黑丝御姐`、`体贴暖男`、`好色渣男`，均在 `personas/` 下。
- 切换只影响后续回复的 system 提示词，历史记忆保持不变。

## 四、运行

最简单的方式是双击 `start.bat`。首次运行会自动创建 `.venv`、安装 SDK wheel 和依赖；之后直接启动。
SDK wheel 会从 `..\HandWeChat\dist\sdk\` 或 `.\wheels\` 查找。已有 `.venv` 时，`start.bat` 会检查 SDK 和依赖，缺失时自动安装。

也可以手动执行：

```bash
.venv\Scripts\python.exe -m handwechat_llm --config config.json
```

或执行：

```powershell
powershell -ExecutionPolicy Bypass -File start.ps1
```

日志在 `data/logs/llm_app.log`；会话记忆保存在 `HandWeChat-Memory` 的
`data/memory.db`，本应用不再写本地记忆文件。

## 行为细节

### 触发与记录

- 未 @ 的消息只返回 `rewrite`；用户消息和机器人回复由 `dispatch` 写入共享记忆。
- `type=time` 的时间分隔符消息直接忽略，不回复。
- 只有正文包含 `@饭人休闲传`、`＠饭人休闲传`、`@ 饭人休闲传` 等提及形式时才回复。
- 多个别名按最长优先匹配；命中的 @ 提及会被去掉，只用来判断是否回复。
- 只有 @ 没有正文时，回复 `reply.empty_mention_reply`。
- `机器人列表` 和 `切换机器人-人格名` 作为人格指令直接处理，不调用模型，也不会带上 @ 发言人；不加 @ 时整条消息完全匹配才会触发。
- 消息带上发送者（`张三：内容`）；连续多人发言在喂给模型时会合并成一段 user 消息。

### 记忆与压缩

- 记忆存储在 `HandWeChat-Memory`（SQLite），以归一化后的 `chat_title` 为键；
  结尾的成员数括号和全角字符由服务端统一处理。
- `dispatch` 是唯一写入方：用户消息在归一化后写入，机器人回复通过 `bot_reply` 写入。
  本应用按 `message_id` 读取上下文，不再落盘。
- 上下文包含摘要（`memory.include_summary`）和最近 `max_messages` 条 / `max_chars` 字。
  本应用自己的机器人回复作为 assistant 出现，其他应用回复带 `[机器人:app_id]` 标签。
- 如果返回的上下文里没有当前 `@` 消息（例如 dispatch 未运行），本应用会把它补到消息列表末尾。
- 压缩由记忆服务负责：条数或字符数超阈值时，在最后一次写入静默 60 秒后后台压缩；
  超过硬上限立即压缩。失败会保留原文并退避重试，只有超过硬上限才丢弃最旧消息。
- 会话名来自网关推送的上下文；切换会话后约 2 秒内到达的消息可能仍记在上一个
  会话名下（网关 `health_poll_seconds` 默认 2 秒）。
- 纯图片回复记为 `[图片]`；文本+图片记为 `文本 [图片]`。
- 详细参数与接口见 [HandWeChat-Memory/README.md](../HandWeChat-Memory/README.md)。

### 回复

- 模型回复按 `reply.max_chars` 在段落/句末切分，逐条通过网关发送。
- 模型回复前加 `reply.prefix`（默认 `AI:`）以区分其他应用的消息；切分后每条都加，
  前缀字数计入 `max_chars`。`reply.error_reply` 和空 @ 提示不加前缀。
- 模型自己吐出的开场装饰会先被清掉再加前缀：开头重复的 `AI:`、`[机器人:…]`
  和 `[@某人]` 标签都会被剥离，避免出现 `AI: AI: AI: …` 这样的叠加。
- 记忆里的历史同样处理：本应用回复开头的发送前缀在拼 prompt 前剥离，防止模型
  照着历史模仿前缀；`system_prompt` 末尾也会追加格式约束。
- 模型超时或报错时发送 `reply.error_reply`，本次失败不影响后续消息。
- 每个聊天一条串行队列，保证同一会话的回复按到达顺序生成和发送。
- 网关断线期间未发出的回复不会补发；重连后新消息正常处理。

## 排查

| 现象 | 排查方向 |
| --- | --- |
| 连不上网关 | 网关是否启动；跨机时 `listen_host` 是否 `0.0.0.0`；8100 是否放行 |
| 关闭码 4401 | `gateway.token` 与网关配置不一致 |
| 关闭码 4404 | 应用未注册或 `enabled: false` |
| 完全收不到 offer | 网关条目是否 `enabled`；`rules` 是否被写成了关键词；`groups` 白名单 |
| 回复没有历史上下文 | HandWeChat-Memory 是否启动；`memory.enabled` 是否为 `true`；`memory.base_url` / `token` 是否与记忆服务一致 |
| 记忆里没有用户消息 | `dispatch` 是否在运行；它才是唯一写入方；查看记忆服务日志 |
| 其他机器人回复没进记忆 | `dispatch` 是否收到 `bot_reply`；网关是否为支持 `bot_reply` 的版本；`dispatch` 的 SDK 是否包含 `BotReply` |
| 切会话后消息记到旧会话 | 网关 `health_poll_seconds` 的轮询窗口；可调小，或让网关在 offer 里附带会话名 |
| 模型返回 401 | `llm.api_key` 未填或无效 |
| 机器人不回复 @ 消息 | 消息是否被前面应用 consume；看日志是否有 `模型调用失败` 或 `回复发送失败` |
| 重复回复 | 检查 `runtime.min_confidence`；OCR 重复消息的可信度是 0.7/0.4/0.1 |
| 偶尔被跳过 | 前面应用耗时耗尽网关 `round_deadline_ms`，可调大该值 |

## 测试

```bash
.venv\Scripts\python.exe -m pytest -q
```
