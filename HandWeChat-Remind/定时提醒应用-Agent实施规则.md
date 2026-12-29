# 定时提醒应用 · 构建方案（交付给 Agent 的实施规格）

> 本文是可直接交给构建 Agent 执行的实施规格。凡标注 **【必须】** 的是验收硬性条件；标注 **【建议】** 的为质量要求；标注 **【可选】** 的为后续扩展，首版可不做。

---

## 1. 项目概述

### 1.1 目标
构建一个运行在 HandWeChat 网关上的**消息消费应用**，实现微信群内的定时提醒功能。用户发送 `@机器人名字{触发时间}提醒我[消息]`，应用解析并登记提醒，到点后由应用主动通过网关 `send` 帧发出提醒。

### 1.2 运行形态
- 独立 Python 进程，通过 WebSocket 连接网关 `ws://127.0.0.1:8100/api/v1/gateway/ws/app`。
- 应用与网关之间只做两件事：**接收 `offer` 并回 `decision`**、**主动发 `send` 帧**。
- 定时逻辑完全在应用进程内，不依赖网关计时。

### 1.3 非目标（首版不做）
- 不做 Web 管理界面、不做提醒列表查询命令（【可选】见 12.3）。
- 不做多机器人实例分片。
- 不做跨群定向发送（受网关 `send` 路由限制，见 9.3）。
- 不实现置顶（`pin`），本应用与置顶语义无关。

---

## 2. 功能需求（FR）

| 编号 | 需求 | 优先级 |
| --- | --- | --- |
| FR-1 | 识别形如 `@机器人名字{触发时间}提醒我[消息]` 的消息，其中 `[消息]` 可省略 | 必须 |
| FR-2 | `{触发时间}` 支持一次性时间表达式，到点触发一次后删除 | 必须 |
| FR-3 | `{触发时间}` 支持 5 字段 / 6 字段 cron 表达式，到点触发且保留 | 必须 |
| FR-4 | 触发时发送 `[@群昵称] {消息}`；消息为空时发送 `[@群昵称] 你设定的时间到了。`；`sender` 为空时省略提及 | 必须 |
| FR-5 | 登记成功时回一条 @ 登记人的确认；格式错误时回错误提示 | 必须 |
| FR-6 | 不匹配格式的消息返回无改动 `rewrite`，不消费 | 必须 |
| FR-7 | 提醒列表持久化到本地文件，进程重启后恢复 | 必须 |
| FR-8 | 一次性提醒若在应用停机期间已过期，重启后补发一次再删除 | 必须 |
| FR-9 | cron 提醒重启后不补发历史周期，从上次触发点继续 | 必须 |
| FR-10 | 发送失败时不移除/不推进，下一轮重试 | 必须 |

---

## 3. 非功能需求（NFR）

| 编号 | 要求 |
| --- | --- |
| NFR-1 | `on_offer` 回调必须轻量（解析 + 落盘 + 返回 Decision），不得在其中做网络 I/O 或 sleep；总耗时目标 < 50ms |
| NFR-2 | 调度循环 tick 间隔 1 秒，单次 tick 不得阻塞事件循环 |
| NFR-3 | 所有回复必须走 `send` 帧，**禁止**直连 HandWeChat `/api/v1/send` |
| NFR-4 | 持久化写入需原子（先写临时文件再 `os.replace`），避免写坏 JSON |
| NFR-5 | 日志包含 `offer_id` / `dispatch_id` / `request_id` 以便排查 |
| NFR-6 | 依赖仅限 `handwechat-gateway-sdk`、`croniter`、`python-dateutil`；不得引入 OCR/GUI 依赖 |

---

## 4. 系统架构

```
┌─────────────────────────────────────────────┐
│                  应用进程                    │
│                                             │
│  ┌──────────────┐      ┌─────────────────┐  │
│  │ GatewayClient│◄────►│  OfferHandler   │  │
│  │  (SDK)       │      │  解析/登记/回复  │  │
│  └──────┬───────┘      └────────┬────────┘  │
│         │ send()                │ 读写       │
│         │                       ▼           │
│  ┌──────┴───────┐      ┌─────────────────┐  │
│  │ Scheduler    │◄────►│ ReminderStore   │  │
│  │ 每秒 tick    │      │ 内存 + JSON 落盘 │  │
│  └──────┬───────┘      └─────────────────┘  │
│         │ 到点                              │
│         └────► client.send(text, request_id)│
└─────────────────────────────────────────────┘
              │ WebSocket
              ▼
         HandWeChat 网关 ──► 微信
```

**职责边界**：
- `GatewayClient`（SDK）：握手、心跳、`offer` 分发、`send` 帧、回执回调、自动重连。
- `OfferHandler`：正则解析、时间解析、登记提醒、生成 `Decision`。
- `ReminderStore`：提醒 CRUD、原子持久化、线程安全锁。
- `Scheduler`：每秒扫描到期项、调用 `send`、推进/删除状态。

---

## 5. 技术栈与依赖

```txt
python >= 3.10
handwechat-gateway-sdk>=2026.11.22   # 网关客户端（protocol 2）
croniter                 # cron 解析
python-dateutil          # 常见时间字符串解析
```

安装：

```bash
pip install handwechat-gateway-sdk croniter python-dateutil
```

---

## 6. 目录结构

```
reminder-app/
├── README.md
├── requirements.txt
├── config.json                # bot_name / app_id / token / 路径
├── main.py                    # 入口：装配 + asyncio.run
├── reminder/
│   ├── __init__.py
│   ├── models.py              # Reminder dataclass
│   ├── store.py               # ReminderStore（持久化）
│   ├── time_parser.py         # 时间/cron 解析
│   ├── handler.py             # OfferHandler
│   ├── rules.py               # 网关侧匹配规则生成（hello.rules）
│   ├── scheduler.py           # Scheduler
│   └── app.py                 # ReminderApp 装配
├── data/
│   └── reminders.json         # 运行时生成
└── tests/
    ├── test_time_parser.py
    ├── test_store.py
    ├── test_handler.py
    └── test_scheduler.py
```

---

## 7. 数据模型

### 7.1 `Reminder`（`reminder/models.py`）

```python
@dataclass
class Reminder:
    id: str                      # uuid4
    trigger_time: str            # 原始表达式，如 "12:30" 或 "30 12 * * *"
    is_cron: bool
    sender: str                  # 微信发送者标识（offer.sender）
    message: str                 # 可为空字符串
    dispatch_id: str             # 触发登记的那条 offer 的 dispatch_id
    created_at: str              # ISO8601，登记时刻
    trigger_dt: str | None       # 一次性：下次触发 ISO8601
    last_fired: str | None       # cron：上次触发 ISO8601
    chat_title: str = ""         # 登记时所在会话名；空表示未绑定
    chat_type: str | None = None # 会话类型（group/friend），Web 登记为 None
```

**约束**：
- `is_cron=True` 时 `trigger_dt` 为 `None`，`last_fired` 初始为 `None`。
- `is_cron=False` 时 `trigger_dt` 非空，`last_fired` 恒为 `None`。
- `chat_title` 为空表示未绑定会话（旧数据），`matches_chat()` 恒为 False，调度永不触发。
- `chat_title` 一律去掉末尾的群人数括号（如 `888种田大队（71）` → `888种田大队`），见 `strip_group_count()`：登记（微信当前会话、Web 手填）和加载旧数据时都会清洗，保证会话改名/人数变化不影响匹配。
- 到点前必须用 `Reminder.matches_chat(当前会话名, 当前会话类型)` 判断当前聊天是否就是绑定会话。
- 提供 `created_dt()` / `trigger_datetime()` / `last_fired_dt()` 三个便捷方法，解析失败抛 `ValueError`。

### 7.2 持久化格式（`data/reminders.json`）

```json
[
  {
    "id": "a1b2...",
    "trigger_time": "12:30",
    "is_cron": false,
    "sender": "张三",
    "message": "喝水",
    "dispatch_id": "9f8c2e1a...",
    "created_at": "2026-11-18T09:00:00",
    "trigger_dt": "2026-11-18T12:30:00",
    "last_fired": null,
    "chat_title": "家人群",
    "chat_type": "group"
  }
]
```

**写入要求【必须】**：先写 `reminders.json.tmp`，`flush` + `fsync` 后 `os.replace` 覆盖正式文件。

---

## 8. 消息解析规格

### 8.1 消息格式

```
@机器人名字{触发时间}提醒我[消息]
```

### 8.2 正则

```python
pattern = re.compile(
    rf"^@\s*{re.escape(bot_name)}[\s\u2005]*(.+?)提醒我\s*(.*)$",
    re.DOTALL,
)
```

- 第 1 捕获组 = `{触发时间}`（非贪婪，遇到第一个「提醒我」停止）
- 第 2 捕获组 = `[消息]`（可为空）
- `[\s\u2005]*` 用于兼容 @ 后的空格与零宽空格

### 8.3 解析判定顺序

```
1. 用 8.2 正则匹配 → 不匹配则 Decision.rewrite()
2. 取 group(1) 去首尾空白 → 空则回错误提示（consume）
3. is_cron(group(1)) 为真 → 按 cron 登记
4. 否则 parse_once(group(1)) → None 则回格式错误提示（consume）
5. 否则按一次性登记
```

### 8.4 回复文案（【建议】措辞可微调，语义不变）

| 场景 | 回复 |
| --- | --- |
| 一次性登记成功 | `[@群昵称] 好的，我会在 {YYYY-MM-DD HH:MM} 提醒你。` |
| cron 登记成功 | `[@群昵称] 好的，我会按 cron 表达式 {expr} 提醒你。` |
| 触发时间为空 | `提醒时间不能为空。` |
| 时间格式错误 | `提醒时间格式不正确。支持如 12:30、2026-11-18 12:30、明天12:30、6小时后 或 cron 表达式。` |
| 当前会话未知 | `暂时无法识别当前会话，请先切换到聊天窗口后再登记。` |

---

## 9. 时间表达式解析规格（`time_parser.py`）

### 9.1 `is_cron(s) -> bool`

```
- 按空白 split，字段数必须为 5 或 6，否则 False
- 尝试 croniter.croniter(s, now) 成功则 True，异常则 False
```

> 5 字段 = 分 时 日 月 周；6 字段 = 秒 分 时 日 月 周（croniter 支持秒级）。

### 9.2 `parse_once(s) -> datetime | None`

```
0. 相对时长预处理：匹配「数字 + 可选「个」+ 单位 + 后/以后/之后」
   （单位含 秒/分钟/分/小时/钟头/天/周/星期/礼拜，支持「7小时38分钟后」组合
   与「半小时后」），命中则返回 now + 时长
1. 中文相对日预处理：
   - 前缀 "今天" → 替换为今天日期 "YYYY-MM-DD"
   - 前缀 "明天" → 明天日期
   - 前缀 "后天" → 后天日期
   - 中文时刻改写：`12点`、`12点半`、`12点30分`、`12点整` → `12:00`、`12:30`、`12:30`、`12:00`
2. dateutil.parser.parse(s, fuzzy=False)
   - 抛异常 → 返回 None
3. 若解析结果 < now：
   - 若输入不含明确日期（正则 \d{4}[-/]\d{1,2} 或 \d{1,2}[-/]\d{1,2} 均不匹配）
     → 视为「只给了时间」，逐日 +1 直到 >= now
   - 否则（明确日期已过）→ 返回 None
4. 返回 datetime
```

### 9.3 支持的输入示例（用于测试用例）

| 输入 | 期望 |
| --- | --- |
| `12:30` | 今天 12:30；若已过则明天 12:30 |
| `2026-11-18 12:30` | 该时刻；若已过 → None |
| `明天12:30` | 明天 12:30 |
| `后天 8:00` | 后天 8:00 |
| `6小时后` | 现在 + 6 小时 |
| `7小时38分钟后` | 现在 + 7 小时 38 分钟 |
| `半小时后` | 现在 + 30 分钟 |
| `6小时` | parse_once=None（缺「后」） |
| `12点` | 今天 12:00；若已过则明天 12:00 |
| `12点半` | 今天 12:30；若已过则明天 12:30 |
| `明天8点` | 明天 8:00 |
| `30 12 * * *` | is_cron=True |
| `*/5 * * * *` | is_cron=True |
| `0 9 * * 1-5` | is_cron=True |
| `abc` | is_cron=False, parse_once=None |

---

## 10. 网关协议对接规格

### 10.1 连接与握手
- 使用 SDK：`GatewayClient(app_id, token, rules=..., on_offer=..., on_send_result=...)`。
- SDK 在 `hello` 中固定发送 `protocol: 2`；旧版网关会以 `4400` 拒绝连接，需与网关同步升级。
- `rules` 随 `hello` 上报，网关据此筛出候选应用；未命中的消息不会送达本应用。
- 默认规则由 `bot_name` 生成（`reminder/rules.py`），可用 `config.json` 的 `rules` 覆盖；显式 `[]` 表示全匹配（退回旧行为，不推荐）。
- `run()` 内部完成 `hello`/`welcome`/重连；不可恢复关闭码抛 `GatewayAuthError`，由入口捕获并退出（不重连）。

### 10.2 `offer` → `decision`

| offer 情形 | decision |
| --- | --- |
| 消息不匹配 8.2 正则 | `Decision.rewrite()` |
| 匹配但触发时间非法 | `Decision.consume(response=[ResponseItem.new(text=错误文案)])` |
| 匹配且登记成功 | `Decision.consume(response=[ResponseItem.new(text=确认文案)])` |

- **不得**使用 `pin`。
- **不得**在 `decision` 里带 `response` 以外的副作用；登记发生在 `on_offer` 内同步完成（落盘在毫秒级）。
- response 是全量语义：非 `can_rewrite` 应用必须把 `offer.response` 的已有项原样带回（只带 `id`），再在末尾追加自己的项；否则网关整次忽略 response，回复发不出去。
- 单条 response 文本上限 2000 字符，超限同样整次忽略；应用侧负责截断并加「…」。

### 10.3 主动发送（触发提醒）

```python
await self.client.send(text, request_id=str(uuid.uuid4()))
```

- `text` 规则：
  - 有消息：`f"[@{reminder.sender}] {reminder.message}"`
  - 无消息：`f"[@{reminder.sender}] 你设定的时间到了。"`
  - `sender` 为空（Web 登记）时不加提及，只发正文
- **【必须】** 发送成功判据 = `send()` 未抛异常（已提交给网关），随后才删除/推进状态。
- **【必须】** 在 `on_send_result` 中记录日志：`request_id`、`status`、`final`、`part_index` / `part_count`、`error`。若 `final=True and ok=False`，仅记日志，**不回滚**（保证「一条指令只回复一次」）。

### 10.4 回执对应关系
- `decision` 的每条 response part 都有回执，带原消息 `dispatch_id` + 本次 `offer_id`。
- `send` 帧回执带 `request_id`。
- 应用日志需同时打印二者，便于排查。

### 10.5 已知限制（写入 README）
> `send` 帧只能发往**网关当前活跃聊天**，不支持按会话定向发送。应用用会话名做绑定：到点时当前活跃聊天与提醒绑定的会话不一致就顺延，等切回后再发；未绑定会话的旧数据不触发。用户长期不切回该会话时提醒会一直等待，会话改名后旧提醒也会永久顺延。
>
> `offer` 不携带会话名，登记时取 SDK 维护的 `client.context.chat_title`（`on_chat_changed` / `upstream_state` 更新），登记瞬间切群可能记错会话。

### 10.6 网关侧匹配规则【必须】
- 应用必须在 `hello` 上报 `rules`，禁止依赖兼容模式全匹配，否则无关消息仍会逐个询问本应用。
- 默认规则：`[{"regex": "(?s)(?=.*[@＠]\\s*<bot>)(?=.*提\\s*醒\\s*我)"}]`，其中 `<bot>` 为 `bot_name` 做 NFKC 归一化后逐字符 `re.escape` 并以 `\s*` 连接；`[@＠]` 兼容全角 @，`(?s)` 让 `.` 跨行。
- 规则与 10.2 的入口判断保持等价；`OfferHandler` 的 `@机器人名 + 提醒我` 判断作为兜底保留，防止网关配置放宽规则后误消费。
- 网关配置 `apps[].rules` 优先于 `hello.rules`，运维可覆盖且热加载生效，不需要应用重连。
- 规则限制：单应用最多 32 条、单条 `regex` 最长 200 字符；网关只对原始内容的前 2000 字符做匹配，且不做全角归一化。

---

## 11. 核心模块设计

### 11.1 `ReminderStore`（`store.py`）

```python
class ReminderStore:
    def __init__(self, path: str): ...          # 加载已有文件
    def add(self, r: Reminder) -> None: ...     # 加锁 + 落盘
    def remove(self, rid: str) -> None: ...     # 加锁 + 落盘
    def update(self, r: Reminder) -> None: ...  # 加锁 + 落盘
    def snapshot(self) -> list[Reminder]: ...   # 返回副本，供 tick 遍历
    def get(self, rid: str) -> Reminder | None: ...
```

- 内部 `threading.Lock` 保护 `dict[str, Reminder]`。
- 加载失败（文件损坏）→ 记 error 日志 + 以空列表启动，**不得崩溃**。

### 11.2 `OfferHandler`（`handler.py`）

```python
def _consume(offer: Offer, text: str) -> Decision:
    # 非 can_rewrite 应用必须原样带回已有 response 项，否则整次改动被忽略
    return Decision.consume(
        response=[
            *(ResponseItem.keep(item.id) for item in offer.response),
            ResponseItem.new(text=text[:1999] + "…" if len(text) > 2000 else text),
        ]
    )


def handle(self, offer: Offer) -> Decision:
    content = offer.content or ""
    m = PATTERN.match(content)
    if not m:
        return Decision.rewrite()
    trigger_str = m.group(1).strip()
    msg = m.group(2).strip()
    if not trigger_str:
        return _consume(offer, "提醒时间不能为空。")
    if is_cron(trigger_str):
        self.store.add(Reminder(..., is_cron=True, last_fired=None))
        return _consume(offer, f"[@{offer.sender}] 好的，我会按 cron 表达式 {trigger_str} 提醒你。")
    dt = parse_once(trigger_str)
    if dt is None:
        return _consume(offer, "提醒时间格式不正确。...")
    self.store.add(Reminder(..., is_cron=False, trigger_dt=dt.isoformat()))
    return _consume(offer, f"[@{offer.sender}] 好的，我会在 {dt:%Y-%m-%d %H:%M} 提醒你。")
```

- **【必须】** `handle` 内不得 `await` 网络调用、不得 sleep。
- **【必须】** 任何异常（如落盘失败）用 try/except 兜住，返回 `_consume(offer, "登记失败，请稍后再试。")`，保证不因应用异常拖垮网关轮询（SDK 也会兜底返回无改动 rewrite，但应用自身应更明确）。

### 11.3 `Scheduler`（`scheduler.py`）

```python
async def run(self):
    while True:
        try:
            await self._tick()
        except Exception as e:
            log.error("scheduler tick failed", exc_info=e)
        await asyncio.sleep(1)

async def _tick(self):
    now = datetime.now()
    due = []  # list[(Reminder, sched_dt, is_once)]
    chat_title, chat_type = self.chat_provider()
    for r in self.store.snapshot():
        if not r.matches_chat(chat_title, chat_type):
            continue
        if r.is_cron:
            base = r.last_fired_dt() or r.created_dt()
            next_dt = croniter(r.trigger_time, base).get_next(datetime)
            if now >= next_dt:
                due.append((r, next_dt, False))
        else:
            tdt = r.trigger_datetime()
            if tdt and now >= tdt:
                due.append((r, tdt, True))

    for r, sched_dt, is_once in due:
        text = build_text(r)
        try:
            await self.client.send(text, request_id=str(uuid.uuid4()))
        except Exception as e:
            log.warning("send failed, retry next tick", ...)
            continue
        if is_once:
            self.store.remove(r.id)
        else:
            new_last = advance_cron(r.trigger_time, sched_dt, now)
            r.last_fired = new_last.isoformat()
            self.store.update(r)
```

**cron 推进算法 `advance_cron(expr, from_dt, now)`【必须】**：

```python
cron = croniter(expr, from_dt)
last, nd = from_dt, cron.get_next(datetime)
while nd <= now:
    last, nd = nd, cron.get_next(datetime)
return last
```

目的：进程停机很久后重启，cron 只触发**一次**，并把 `last_fired` 推进到 `now` 之前最后一个周期点，避免「补发风暴」。

**并发保护**：`_tick` 内遍历用 `snapshot()` 副本；写操作走 store 加锁方法。

### 11.4 `app.py` 装配

```python
class ReminderApp:
    def __init__(self, config): ...
    async def run(self):
        self.client = GatewayClient(
            app_id=..., token=...,
            on_offer=self.handler.handle,
            on_send_result=self._on_send_result,
            on_upstream_state=lambda c: log.info(...),
            on_chat_changed=lambda i: log.info(...),
        )
        scheduler_task = asyncio.create_task(self.scheduler.run())
        try:
            await self.client.run()
        finally:
            scheduler_task.cancel()
```

`main.py`：读 `config.json` → `asyncio.run(ReminderApp(cfg).run())`，捕获 `GatewayAuthError` 打印后 `sys.exit(1)`。

---

## 12. 配置

### 12.1 `config.json`

```json
{
  "bot_name": "机器人名字",
  "app_id": "reminder",
  "token": "reminder-token",
  "store_path": "data/reminders.json",
  "log_path": "data/logs/reminder.log"
}
```

可选 `rules`：网关侧匹配规则（格式同《网关应用接入指南》），缺省时由 `bot_name` 自动生成；显式 `[]` 表示全匹配。网关 `gateway_config.json` 的 `apps[].rules` 优先级更高。

### 12.2 网关注册（运维步骤，写入 README）

在网关 `data/gateway_config.json` 的 `apps` 数组加入：

```json
{"id": "reminder", "name": "定时提醒", "priority": 50,
 "token": "reminder-token", "timeout_ms": 800, "hold_seconds": 120}
```

保存后约 2 秒热加载生效。

### 12.3 【可选】扩展命令（首版不做）
- `@机器人名字 我的提醒` → 列出当前 sender 的提醒
- `@机器人名字 取消提醒 {id前6位}` → 删除

如需做，必须在正则里先匹配命令前缀，避免与提醒格式冲突。

---

## 13. 日志规格

- 输出到 stderr + `data/logs/reminder.log`（`RotatingFileHandler`，单文件 10MB，保留 3 份）。
- 关键日志点：

| 事件 | 级别 | 字段 |
| --- | --- | --- |
| 登记成功 | INFO | sender, chat, trigger_time, is_cron, dispatch_id |
| 解析失败 | INFO | content, dispatch_id |
| 发送提交 | INFO | request_id, reminder_id, text |
| 发送回执 | INFO | request_id, status, final, error |
| 发送异常 | WARNING | reminder_id, exc |
| 加载失败 | ERROR | path, exc |
| cron 推进 | DEBUG | expr, from, to |

---

## 14. 测试计划

### 14.1 单元测试（`pytest`，【必须】全部通过）

**`test_time_parser.py`**
- 覆盖 9.3 表格全部用例。
- 边界：`23:59` 在 `00:01` 时解析 → 当天 23:59；`23:59` 在 `23:59:30` 时解析 → 明天 23:59。
- cron：`30 12 * * *`、`*/5 * * * *`、`0 9 * * 1-5`、`0 0 1 * *`、`abc`、`1 2 3`（字段不足）。

**`test_store.py`**
- add/remove/update/snapshot 正确。
- 落盘后重新加载内容一致。
- 文件损坏时加载不抛异常，返回空列表。
- 原子写：模拟写入中途崩溃（mock `os.replace` 抛异常）后原文件仍完整。

**`test_handler.py`**
- 不匹配消息 → `Decision.rewrite()`。
- 已有 response 项在 consume 时原样带回（只带 `id`），自己的文案追加在末尾。
- 超长回复截断到 2000 字符并以「…」结尾。
- `@机器人名字12:30提醒我喝水` → consume，store 中有 1 条，`message="喝水"`。
- `@机器人名字12:30提醒我` → consume，`message=""`。
- `@机器人名字提醒我喝水`（缺时间）→ consume 错误提示。
- `@机器人名字明天12:30提醒我开会` → consume，`trigger_dt` 为明天。
- `@机器人名字30 12 * * *提醒我喝水` → consume，`is_cron=True`。
- `@机器人名字abc提醒我` → consume 格式错误。
- 当前会话名为空时 → consume 提示，store 中不产生提醒。
- 登记的提醒写入当时的会话名；`我的提醒` 条目末尾带 `· 会话名` 后缀。

**`test_rules.py`**
- 默认规则命中普通指令、全角 `＠`、机器人名字间空格、`提 醒 我`、全角空格、顺序颠倒的指令。
- 只有 @ 没有「提醒我」、只有「提醒我」没有 @、其他机器人名 → 不命中。
- 机器人名含正则特殊字符时正确转义。
- 当前机器人名的规则长度不超过网关 200 字符上限。

**`test_scheduler.py`**（用 `freezegun` 冻结时间）
- 一次性提醒到点：`send` 被调用一次，文本正确，store 移除。
- 无消息：文本为 `[@sender] 你设定的时间到了。`
- `send` 抛异常：store 保留，下一 tick 重试。
- cron 提醒到点：`last_fired` 被推进，提醒保留。
- cron 停机 1 天重启：只触发 1 次，`last_fired` 推进到最近周期。
- 一次性提醒过期（模拟重启）：触发 1 次后移除。
- 会话绑定：当前聊天与提醒绑定的会话不一致时保留并顺延，切回后发出。
- 未绑定会话的旧提醒永不触发。
- `chat_type` 不一致时顺延（仅在双方都有值时比较）。
- 同一时刻只发送与当前会话匹配的提醒。

### 14.2 集成测试（【建议】手动或脚本）
1. 启动网关 + 应用，检查 `/api/v1/gateway/status` 中 `apps[].connected=true`。
2. 发 `@机器人名字12:30提醒我喝水`，收到确认回复。
3. 用 `date` 命令或改本地时钟到 12:30，收到提醒。
4. `kill` 应用后重启，检查提醒仍在（若未到点）。
5. 发送不匹配消息（如普通聊天），确认应用 `rewrites` 计数增长、`consumes` 不增长。

### 14.3 手工验收清单

- [ ] 应用连上网关，日志出现 welcome。
- [ ] 四种时间格式各登记成功并收到确认。
- [ ] 一次性提醒到点触发一次，再次到点不再触发。
- [ ] cron 每分钟提醒，连续触发多次。
- [ ] 空消息提醒文案正确。
- [ ] 重启后一次性未到点提醒仍生效。
- [ ] 重启后过期一次性提醒补发一次。
- [ ] 重启后 cron 不补发历史周期。
- [ ] 登记后切到别的会话，到点不发送；切回后补发。
- [ ] Web 新建提醒未填会话名时被拒绝。
- [ ] 网关断开时应用日志有重连记录；网关恢复后继续工作。
- [ ] `gateway.log` 中 `tried` / `consumed_by` 显示 reminder 只在匹配时消费。

---

## 15. 错误处理矩阵

| 异常 | 处理 |
| --- | --- |
| 正则不匹配 | `Decision.rewrite()` |
| 触发时间为空 | consume 错误提示 |
| 时间解析失败 | consume 错误提示 |
| 当前会话与绑定会话不一致 | 保留提醒，下一 tick 重试 |
| croniter 解析异常 | 归为时间解析失败 |
| store 落盘异常（on_offer 内） | 捕获 → consume "登记失败，请稍后再试。" |
| `send()` 抛异常 | WARNING 日志，保留提醒，下 tick 重试 |
| `send_result final=True ok=False` | INFO/WARNING 日志，不回滚 |
| 持久化文件损坏 | ERROR 日志，空列表启动 |
| `GatewayAuthError` | 打印原因，进程退出码 1 |
| 其他未捕获异常 | 记录 `exc_info`，进程不退出（由 SDK 重连） |

---

## 16. 交付物清单

| 文件 | 说明 |
| --- | --- |
| `main.py` | 入口 |
| `reminder/*.py` | 7 个模块（见第 6 节） |
| `config.json` | 配置模板 |
| `requirements.txt` | 依赖 |
| `tests/*.py` | 单元测试 |
| `README.md` | 安装、网关注册、启动、排障（含 9.3 限制说明） |
| `data/reminders.json` | 运行时生成，不入库 |

---

## 17. 验收标准（Definition of Done）

1. **【必须】** `pytest tests/` 全部通过，覆盖率 ≥ 80%（`time_parser` 与 `scheduler` 重点覆盖）。
2. **【必须】** 14.3 手工验收清单全部勾选。
3. **【必须】** 代码通过 `ruff check` 与 `mypy --ignore-missing-imports`（无 error）。
4. **【必须】** `on_offer` 路径内无网络 I/O 与 sleep；用测试断言 `handle()` 返回耗时 < 50ms（可 mock store 落盘）。
5. **【必须】** 所有对外回复均通过 `client.send` 或 `Decision.consume(response=[ResponseItem.new(text=...)])`，代码中无 `requests` / `httpx` 调用 HandWeChat。
6. **【必须】** README 含网关注册片段、启动命令、已知限制（9.3）。
7. **【建议】** 日志能凭 `dispatch_id` 从 `gateway.log` 与 `reminder.log` 串起一条提醒的全生命周期。
8. **【必须】** `hello` 上报 `rules`；默认规则覆盖本节列出的 OCR 变形，且 `/api/v1/gateway/status` 中 `apps[].rules.mode` 为 `rules`。

---

## 18. 实施步骤（给 Agent 的执行顺序）

1. **脚手架**：建目录、`requirements.txt`、`config.json`、空的 `tests/`。
2. **`models.py`**：实现 `Reminder` + 三个 dt 方法。
3. **`time_parser.py`**：实现 `is_cron` / `parse_once`，同步写 `test_time_parser.py` 并跑通。
4. **`store.py`**：实现原子持久化 + 锁，写 `test_store.py` 跑通。
5. **`handler.py`**：实现正则与登记逻辑，写 `test_handler.py` 跑通。
6. **`scheduler.py`**：实现 tick / 发送 / 推进，用 `freezegun` 写 `test_scheduler.py` 跑通。
7. **`app.py` + `main.py`**：装配 SDK 与调度任务，处理 `GatewayAuthError`。
8. **日志与 README**：按第 13、16 节补齐。
9. **联调**：按 14.2 与真实网关跑一遍，修复差异。
10. **收尾**：`ruff` + `mypy` + 全量 `pytest`，对照第 17 节逐项勾选，输出验收报告。

---

## 19. 风险与决策记录

| 风险 | 影响 | 决策 |
| --- | --- | --- |
| 微信 @ 提及需与群内显示名完全一致 | 昵称不匹配时退化为普通文本 | 按 HandWeChat 支持的 `[@群昵称]` 语法发送（`build_text` 单点生成）；昵称来自 OCR 识别，存在识别误差风险；发送键需设为 Ctrl+Enter |
| `send` 发往当前活跃聊天 | 提醒可能发错群 | 首版接受，README 明示；扩展需网关支持定向发送 |
| cron 秒级字段与 1s tick 精度 | 秒级 cron 可能延迟 ≤1s | 可接受；如需更高精度改 tick 为 0.2s，但会增加 CPU |
| 落盘频率（每次登记/触发都写） | 高频 cron 写放大 | 首版接受；若单文件 > 1MB 或 QPS 高，改为追加 WAL |
| 多实例同时连同一 app_id | 旧连接被 4009 关闭 | README 注明单实例部署；如需 HA 需网关支持 |
| `dispatch_id` 重启后重分配 | 不可作长期键 | 提醒列表用自己的 `uuid` 作主键，`dispatch_id` 仅用于排查 |
