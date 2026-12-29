# HandWeChat 指令归一 / 派发应用

作为 HandWeChat 网关链路里的第一个消费应用运行：把同一条指令的各种写法归一成标准指令，再 `rewrite` 放行给下游应用。

```text
signin / 签 到 / 打卡            -> 签到
@小助手 signin / @小助手signin   -> @bot 签到
signin@小助手                    -> @bot 签到
@张三 signin / @张三signin       -> @张三 签到
signin@张三                      -> @张三 签到
```

无法识别的消息原样放行，不产生回复。

启用 `llm` 后，本地规则未命中、且消息 `@` 了机器人的文本会交给大模型判断意图，
再由配置模板拼成标准指令；不相关、超时或低置信度一律原样放行。归一前会从
`HandWeChat-Memory` 取一小段最近聊天记录，帮助理解「他/她/这个/再来一次」这类指代。

本应用同时是共享记忆的唯一写入方：归一完成后的用户消息、网关广播的机器人回复
都写进记忆服务，供 LlmChat 和其他应用读取。

## 安装

需要 Python 3.11+。

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

`handwechat-gateway-sdk` 还没有发布到包索引时，先从 HandWeChat 仓库构建并安装 wheel：

```bash
.venv\Scripts\pip install D:\Work\CodexProjects\HandWeChat\dist\sdk\handwechat_gateway_sdk-2026.11.23-py3-none-any.whl
```

## 配置

复制 `config.example.json` 为 `config.json` 后修改：

```bash
copy config.example.json config.json
```

### gateway

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `url` | `ws://127.0.0.1:8100/api/v1/gateway/ws/app` | 网关 WebSocket 地址。 |
| `app_id` | `dispatch` | 与网关 `gateway_config.json` 中的 `id` 一致。 |
| `token` | 空 | 与网关配置的 `token` 一致。 |
| `reconnect_seconds` | `3.0` | 断线重连间隔，最小 0.5。 |

### 机器人名字

| 字段 | 说明 |
| --- | --- |
| `bot_names` | 需要改写成 `@bot` 的机器人名字列表，支持多个，匹配时最长优先。 |
| `canonical_mention` | 统一后的 mention，默认 `@bot`。 |

只有 `bot_names` 和 `canonical_mention` 里的名字会改写成 `@bot`；其他 `@用户名` 保留原名字。

### OCR 关键字替换

OCR 偶尔会读错名字或词，例如 `陈瓜瓜` 被识别成 `陈瓜V瓜`。用 `keyword_replace`
把 OCR 变体全局替换成正确写法：

```json
"keyword_replace": {
  "陈瓜瓜": ["陈瓜V瓜", "陈瓜v瓜", "陈瓜VLL", "陈瓜vLL"]
}
```

- 对整条消息内容和 `offer.sender` 做一次替换，`@陈瓜V瓜调教` -> `@陈瓜瓜调教`，
  即使 Dispatch 不认识 `调教` 也能纠正；
- 大小写不敏感，多个变体最长优先，一次扫描完成，不会连锁替换；
- 是全局替换：正文里出现该片段也会被替换，所以变体要写完整，不要配置过短的片段；
- 变体与正确名相同、变体是正确名的一部分，或同一变体映射到两个正确名时，
  启动或热加载直接报错；
- 发生替换时 `extra.dispatch.keyword_replaced` 为 `true`。

### mention

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `position` | `["prefix", "suffix"]` | 识别前置、后置 mention。 |
| `any_name` | `true` | 是否识别任意 `@用户名`；`false` 时只认 `bot_names`。 |
| `name_pattern` | `^[^\s@]{1,32}$` | 用户名允许的格式。 |
| `no_space_split` | `suffix` | 无空格形式的拆分方式：`suffix` / `bot_only` / `off`。 |
| `min_command_length` | `2` | `suffix` 拆分时指令别名的最小长度。 |
| `protected_names` | `[]` | 不参与后缀拆分的用户名，避免昵称以指令结尾时被误拆。 |

无空格形式的拆分顺序：

1. 先按 `bot_names` 最长前缀匹配：`@小助手signin` -> `@bot 签到`；
2. 不是 bot 名时，再按最长指令别名后缀匹配：`@张三signin` -> `@张三 签到`；
3. 都匹配不到时整段当作用户名，原样放行。

### normalize

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `ignore_case` | `true` | 匹配时忽略英文大小写。 |
| `fullwidth_to_halfwidth` | `true` | NFKC 转换，处理全角 `＠`、全角空格和字母。 |
| `remove_all_spaces` | `true` | 匹配时忽略所有空白，兼容 OCR 的 `签 到`。 |
| `strip_trailing_punctuation` | `true` | 去掉末尾标点，如 `签到！`。 |
| `ocr_confusions` | `{}` | OCR 混淆表：`{"正确片段": ["OCR 可能识别成的片段"]}`，加载时为所有指令和别名生成变体。 |
| `glyph_confusions` | 见下 | 形近字表：从本地 zh-glyph-similarity 数据派生的逐字混淆表。 |

OCR 混淆表用于 OCR 把指令认错的情况，例如 `打劫` 可能被识别成 `打韧`：

```json
"normalize": {
  "ocr_confusions": {"劫": ["韧"]}
}
```

加载时会为每条指令和每个别名生成替换后的变体，`@白面馒头打韧` 归一成
`@白面馒头 打劫`。变体只参与指令匹配（含无空格后缀拆分），不会改写正文；
`regex_aliases` 不参与变体生成。变体与已配置别名冲突时，启动或热加载直接报错。

形近字表按字符逐位生成变体，用于覆盖手写表没列到的常见形近写法：

```json
"normalize": {
  "glyph_confusions": {
    "enabled": true,
    "min_score": 0.87,
    "max_targets": 3,
    "max_variants": 64,
    "data_path": ""
  }
}
```

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 是否启用。 |
| `min_score` | `0.87` | 形近分数阈值，0–1，越高越保守。 |
| `max_targets` | `3` | 每个字符最多取几个形近字。 |
| `max_variants` | `64` | 每个别名最多生成多少条变体，防止组合爆炸。 |
| `data_path` | 空 | 表文件路径，空表示使用包内 `handwechat_dispatch/glyph_confusions.tsv`。 |

自动变体与已有别名冲突时只跳过并记 warning，不影响启动；手写 `ocr_confusions`
冲突仍然报错。表由本地 `zh-glyph-similarity-model/` 派生，运行时不联网：

```bash
python scripts/build_glyph_confusions.py --model-dir zh-glyph-similarity-model
```

数据来自 [zh-glyph-similarity](https://github.com/junwei940302/zh-glyph-similarity)
的 Android AOSP zh-TW 表，数据许可 CC BY 4.0。

### commands

「标准指令 -> 别名列表」：

```json
"commands": {
  "签到": {
    "aliases": ["signin", "checkin", "签 到", "打卡", "qd"],
    "require_bot_mention": false
  },
  "帮助": {
    "aliases": ["help", "怎么用"],
    "require_bot_mention": true
  }
}
```

- `aliases` 可以写空数组，标准指令本身始终可识别。
- 同一个别名映射到两个标准指令时，启动或热加载会直接报错。
- `require_bot_mention: true` 表示只有 `@bot` 才算命中：无 mention 的 `help`、`@张三 help` 都不会改写。
- 别名里不要写 `@`，mention 由 `mention` 层统一处理。

`regex_aliases` 用于普通别名覆盖不了的变化：

```json
"regex_aliases": [
  {"canonical": "签到", "pattern": "^签到(?:啦|了|呀)?$"}
]
```

### llm

本地规则未命中、且消息 `@` 了机器人时，把正文交给大模型判断意图。模型只负责
「选指令 + 抽槽位」，最终文本由这里的 `template` 渲染，模型输出不会直接进入消息。

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `false` | 是否启用。关闭时行为与没有这一层完全一致。 |
| `base_url` | 空 | OpenAI 兼容接口地址，如 `https://ai.meicloud.com/litellm`。 |
| `chat_path` | `/v1/chat/completions` | 补在 `base_url` 后面的路径。 |
| `api_key` | 空 | 明文 key，作为 `Authorization: Bearer` 发送。 |
| `model` | 空 | 模型名。 |
| `temperature` | `0` | 分类任务建议保持 0。 |
| `max_tokens` | `200` | 输出上限。 |
| `timeout_seconds` | `4` | 单次模型调用超时；必须小于网关给本应用的 `timeout_ms`。 |
| `retries` | `0` | 失败重试次数；重试会叠加延迟。 |
| `retry_backoff_seconds` | `0.3` | 重试间隔。 |
| `min_confidence` | `0.7` | 低于该置信度按不相关处理。 |
| `max_input_chars` | `500` | 超过长度的消息不调用模型。 |
| `cache_size` | `256` | 相同文本的结果缓存条数；含 `time` 槽位的归一结果不缓存，`0` 表示不缓存。 |
| `json_mode` | `false` | 是否发送 `response_format: json_object`。 |
| `enable_thinking` | `false` | 是否开启模型思考模式；通过 `chat_template_kwargs.enable_thinking` 传给模型。 |
| `commands` | `[]` | 允许模型选择的标准指令目录。 |

每条指令：

```json
{
  "name": "提醒",
  "description": "让机器人在指定时间提醒某人做某事",
  "template": "{time}提醒我{message}",
  "slots": {
    "time": "触发时间：HH:MM；明天用「明天HH:MM」；相对时间换算成「YYYY-MM-DD HH:MM」",
    "message": {"description": "提醒内容", "required": false}
  },
  "examples": ["9.59吃饭闹钟 -> {time: 9:59, message: 吃饭}"]
}
```

- `template` 里只能使用 `slots` 声明过的槽位，否则配置校验失败。
- 槽位默认必填，写成 `{"required": false}` 表示可为空。
- 名为 `time` 的槽位会再做一次格式归一：`9.59`、`9：59`、`9点`、`12点半`
  分别变成 `9:59`、`9:59`、`9:00`、`12:30`。
- 用户消息首行会带上「当前时间」和按该时间生成的相对时间换算示例，要求模型把
  「6小时后」「半小时后」「一个半小时后」这类说法换算成带日期的
  `YYYY-MM-DD HH:MM`，跨天日期要正确。
- 含 `time` 槽位的归一结果不进入缓存：结果依赖当前时间，缓存复用会变成过期时间。
- 模型只能从 `commands` 里选；选不到、JSON 不合法或请求失败都会原样放行。

示例：

```text
@饭人休闲传 12:00叫我吃饭   -> @bot 12:00提醒我吃饭
@饭人休闲传 9.59吃饭闹钟    -> @bot 9:59提醒我吃饭
@饭人休闲传 6小时之后叫我收船 -> @bot 2026-01-01 15:00提醒我收船
@bot 来张图                 -> @bot 看图
@bot 今天天气怎么样          -> 原样放行
```

改写结果会写入 `extra.dispatch.llm`：

```json
{"command": "提醒", "confidence": 0.95, "latency_ms": 1656, "cached": false}
```

> 网关超时：这一层会占用单条消息的处理时间，必须把网关给 dispatch 的
> `timeout_ms` 调到大于 `timeout_seconds`（建议 `timeout_seconds * 1000 + 5000`，
> 当前配置 15s 对应 20000），并相应放大 `round_deadline_ms`（再留 5000 余量，
> 建议 25000）。否则网关按超时处理，改写结果会被丢弃。

### memory

本应用是共享记忆的唯一写入方：归一完成后把用户消息写入 `HandWeChat-Memory`，
并通过网关 `bot_reply` 写入所有机器人的实际回复；LLM 归一前再读取最近上下文。

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `false` | 是否启用共享记忆。关闭时行为与之前完全一致。 |
| `base_url` | `http://127.0.0.1:8102` | 记忆服务地址。 |
| `token` | 空 | 与 `HandWeChat-Memory/config.json` 的 `apps[].token` 一致。 |
| `timeout_seconds` | `0.5` | 热路径读写超时；超时按不可用处理。 |
| `record` | `true` | 是否写入用户消息和机器人回复。 |
| `context_messages` / `context_chars` | `8` / `800` | 给 LLM 归一用的上下文预算。 |

- 非 `text` 消息（含 `type=time` 分隔符）不写入记忆。
- 写入的是归一化后的正文，下游应用和模型看到的文本一致。
- 机器人回复按 `reply_id + item_id + part_index` 幂等，多段回复不会被去重掉。
- 记忆服务不可用时归一照常进行；连续失败后 30 秒内熔断，不再请求。
- 详细接口与压缩策略见 [HandWeChat-Memory/README.md](../HandWeChat-Memory/README.md)。

### 其它开关

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `emit_extra` | `true` | 把归一结果写入 `extra.dispatch`。 |
| `append_notice` | `false` | 是否追加一条「已归一」的回复，默认静默改写。 |
| `skip_non_text` | `true` | 非 `text` 类型消息直接放行。 |

## 运行

```bash
python -m handwechat_dispatch check-config --config config.json
python -m handwechat_dispatch test "签 到" "@张三signin" "signin@小助手"
python -m handwechat_dispatch test --llm "@饭人休闲传 9.59吃饭闹钟"
python -m handwechat_dispatch run --config config.json
```

`test` 不连网关，只验证配置和归一结果；加 `--llm` 时，本地规则未命中的
`@机器人` 消息会实际调用模型（需要 `llm.enabled` 为 `true`）。

```json
{"input": "@张三signin", "output": "@张三 签到", "changed": true, "reason": "command", "command": "签到", "alias": "signin", "mention": "张三", "addressed": true, "addressed_to_bot": false}
```

### 启动横幅

`run` 启动时会先打印字符画 LOGO 和启动信息（版本、配置文件、网关地址、应用 ID、重连间隔、指令 / 别名数量、机器人名、LLM 归一状态、Python 版本、启动时间），输出到标准输出；后台运行时落在 `data/logs/dispatch.out.log`。信息里不包含 `gateway.token` 和 `llm.api_key`。`test` / `check-config` 不打印横幅。

## 后台运行

`scripts/dispatch.ps1` 用 PID 文件管理后台进程，日志写到 `data/logs/`：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\dispatch.ps1 -Action start
powershell -ExecutionPolicy Bypass -File scripts\dispatch.ps1 -Action status
powershell -ExecutionPolicy Bypass -File scripts\dispatch.ps1 -Action stop
powershell -ExecutionPolicy Bypass -File scripts\dispatch.ps1 -Action restart
```

也可以直接双击 `scripts\start-dispatch.bat` / `scripts\stop-dispatch.bat`。

- 已在运行时会提示 PID，不会重复启动。
- 启动失败会提示查看 `data/logs/dispatch.err.log`。
- 标准输出在 `data/logs/dispatch.out.log`，业务日志在 `data/logs/dispatch.err.log`。

## 网关注册

在网关的 `data/gateway_config.json` 里登记：

```json
{
  "id": "dispatch",
  "name": "指令归一",
  "priority": 1,
  "token": "dispatch-token",
  "timeout_ms": 5000,
  "can_rewrite": true,
  "rules": []
}
```

- `priority` 必须比下游应用都小，否则消息可能先被下游消费。
- `can_rewrite: true` 是改 `content` 和写 `extra` 的前提。
- `rules: []` 表示全匹配，所有消息都会先经过这里；配置改了不需要重连。
- 如果网关配置里写了 `apps[].rules`，它会覆盖应用上报的 `hello.rules`，需要确保规则能命中要归一的消息。
- 启用 `llm` 时 `timeout_ms` 必须大于 `llm.timeout_seconds`（建议 5000），同时把网关的 `round_deadline_ms` 放大到 10000 左右，否则模型调用会被网关超时截断，改写结果丢失。

## 下游应用怎么判断

- 没带 `@` 的消息保持标准指令，例如 `签到`；原来的 `^签到$` 规则继续有效。
- 带了 `@` 的消息统一成 `@bot 签到`；下游可以匹配 `^@bot\s+签到$`，或读取 `extra.dispatch.command`。
- 网关改写后会按新内容重新匹配剩余候选。如果下游规则是 `^签到$`，它不会收到 `@bot 签到`；可以用 `{"keywords": ["签到"]}` 或 `{"regex": "^@bot\\s+签到$"}`。
- `extra.dispatch` 字段：

```json
{"raw": "@张三signin", "command": "签到", "alias": "signin",
 "mention": "张三", "addressed": true, "addressed_to_bot": false,
 "reason": "command"}
```

LLM 改写时 `reason` 为 `llm`，并额外带 `llm` 字段：`command` / `confidence` /
`latency_ms` / `cached`。

## 热加载

`commands`、`bot_names`、`canonical_mention`、`keyword_replace`、`mention`、`normalize`、`llm`、
`emit_extra`、`append_notice`、`skip_non_text` 修改后自动生效，不需要重启。

`gateway` 下的连接参数（`url` / `app_id` / `token` / `reconnect_seconds`）需要重启进程。

配置写坏时保留旧配置并记录错误日志，不会让进程退出。

## 已知边界

1. 一条消息只处理一个 mention：只认开头或结尾，中间出现的 `@` 不处理。
2. 无空格后缀拆分依赖指令别名。昵称本身以别名结尾时可能误判，例如昵称 `小签到`、消息 `@小签到` 会被拆成 `@小 签到`。用 `protected_names` 排除，或把 `no_space_split` 改为 `bot_only` / `off`。
3. `@张三` 这种只有 mention、没有指令的消息原样放行；`@小助手` 会归一成 `@bot`。
4. 非 `text` 类型消息默认不处理。
5. 归一结果幂等：`@bot 签到` 再归一仍然是 `@bot 签到`。
6. LLM 层只处理「`@bot` 且本地规则未命中」的文本；`@张三` 和非文本消息不会调用模型。
7. 模型调用是同步等待的，单次耗时约 1~3 秒，期间 SDK 不处理该连接上的其他帧；
   连续多条需要模型判断的消息会排队。
8. LLM 输出会做模板和槽位校验，但不保证模型一定理解正确；低置信度会原样放行。

## 测试

```bash
python -m unittest discover -s tests -v
```
