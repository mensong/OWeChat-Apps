# 任务：实现"微信消息防撤回"网关应用（OCR 消息源 · 精简引号兼容版）

## 一、背景

你要构建一个运行在 HandWeChat 网关上的消息消费应用（Python，WebSocket）。网关会按优先级依次把消息以 `offer` 帧推给应用，应用必须返回 `decision`（`rewrite` 或 `consume`）。应用也可以主动用 `send` 帧发消息，但 `send` 只能发到"当前活跃聊天"，无法定向到指定群/人。

请先阅读随附的《网关应用接入指南》，重点理解：
- 无改动 `rewrite` 会放行给下一个应用，`consume` 会截断后续应用
- `offer.sender`、`offer.content`、`offer.message.id`、`offer.dispatch_id` 的语义
- `decision.consume(response=[...])` 是快路径回复
- 当前协议为 protocol 2：`hello` 必须带 `"protocol": 2`，SDK 会自动上报；应用侧使用 `rewrite` / `response` API。

## 二、功能目标

实现"消息防撤回"：应用在内存中记录每条消息；当收到"撤回提示"时，回复被撤回的原始消息内容。

撤回事件的真实表现形式（已由用户实测确认）：网关会推一条普通 `offer`，`content` 形如：

```
“是你的益达”撤回了一条消息
```

即 `“{昵称}”撤回了一条消息`。

**关键约束：消息内容来自 OCR，不是原始文本。** 因此：
- 引号可能是**中文双引号 `“”`、英文双引号 `""`、中文单引号 `‘’`、英文单引号 `''`** 四种之一（本版本只兼容这四种，不做更多扩展）；
- 引号可能被 OCR 漏识别（变成无引号）；
- 引号前后、后缀前后可能有空格、零宽空格 `\u2005`、全角空格 `\u3000`；
- 后缀 "撤回了一条消息" 可能被 OCR 识别成 "撤回了消息"、"撤回1条消息"、"撤回了一条 消息" 等变体；
- 昵称本身可能被 OCR 识别出错别字——**这点本应用不处理**，由后续"昵称→sender 映射"二期解决。

**因此解析策略必须是：宽松后缀匹配 + 严格引号字符集 strip。** 具体见第三节。

## 三、核心逻辑（严格按此实现，不要自行扩展）

### 3.1 数据结构

内存中维护一张字典：`dict[str, list[MessageRecord]]`，key 为**用户标识**，value 为该用户最近消息的列表（按时间升序）。

```python
@dataclass
class MessageRecord:
    content: str          # 消息文本
    received_at: datetime # 收到时间
    msg_id: str           # offer.message.id，仅用于日志排查
```

**不持久化**。进程重启后历史清空，这是可接受的（README 中说明）。

### 3.2 OCR 兼容解析（核心）

**不要用单一正则硬抠昵称**。分两步：先用宽松后缀正则剥离"撤回了一条消息"，再对剩余前缀做引号字符集 `strip`。

```python
# 后缀：宽松匹配 OCR 可能的各种变体
# "撤回了一条消息" / "撤回了消息" / "撤回1条消息" / "撤回了一条 消息" / "撤回 一条消息"
RECALL_SUFFIX_RE = re.compile(
    r'撤回[\s\u3000\u2005]*(?:了[\s\u3000\u2005]*)?(?:一|1)?[\s\u3000\u2005]*(?:条)?[\s\u3000\u2005]*消息[\s\u3000\u2005]*$'
)

# 只兼容四种引号：中文双引号 “” (U+201C/U+201D)、英文双引号 "" (U+0022)、
# 中文单引号 ‘’ (U+2018/U+2019)、英文单引号 '' (U+0027)
QUOTE_CHARS = '"\'“”‘’'

# strip 时一并清掉的空白（含 OCR 常见的零宽、全角空格）
BLANK_CHARS = ' \t\u3000\u2005\u200b\ufeff'


def parse_recall(content: str) -> str | None:
    """解析撤回提示，返回昵称；不是撤回提示则返回 None。"""
    if not content:
        return None
    text = content.strip(BLANK_CHARS)
    m = RECALL_SUFFIX_RE.search(text)
    if not m:
        return None
    prefix = text[:m.start()]
    # 两端去引号 + 空白
    nick = prefix.strip(QUOTE_CHARS + BLANK_CHARS)
    if not nick:
        return None
    return nick
```

**要求**：
- `parse_recall` 是纯函数，不依赖 self；
- 后缀正则以 `$` 锚定，防止把普通聊天中的"撤回"字样误判；
- `strip` 顺序：先 `strip(BLANK_CHARS)` 清外层空白 → 剥离后缀 → 再 `strip(QUOTE_CHARS + BLANK_CHARS)` 清引号和残余空白；
- **`QUOTE_CHARS` 只含这 8 个字符**：`"` `'` `“` `”` `‘` `’`，不要扩充到全角、直角、法式等其它引号。

### 3.3 普通消息处理

收到一条非撤回的 `offer` 时：

1. 取该用户的消息列表（key 用 `offer.sender`；若列表不存在则新建）
2. **清理列表中 `received_at` 距现在超过 130 秒的记录**（从头删除，因为列表按时间升序）
3. 把当前消息 `append` 到列表末尾
4. 返回 `Decision.rewrite()` —— **必须 rewrite，不能 consume**，否则会截断提醒、游戏等其他应用

### 3.4 撤回消息处理

调用 `parse_recall(content)`：

1. 返回 `None` → 不是撤回提示，走普通消息逻辑（3.3）
2. 返回 `nick` → 按以下步骤处理：
   - 在字典中查找该用户的消息列表。**key 匹配规则**：
     - 先用 `nick` 精确匹配；
     - 若找不到，遍历所有 key，找 `key == nick` 或 `key 包含 nick` 或 `nick 包含 key` 的第一条（应对"昵称"与"wxid"不一致的情况，见第六节）；
     - 仍找不到 → 返回 `Decision.rewrite()`，记 WARNING 日志（日志需打印 `nick`）
   - 找到列表后，**再清理一次**超过 130 秒的记录
   - 若列表为空 → 返回 `Decision.rewrite()`，记 WARNING 日志
   - 取**列表最后一条**（最新一条）作为被撤回消息
   - 从列表中 `pop` 掉这条（已撤回，不再参与后续匹配）
   - 返回 `Decision.consume(response=[...])`：保留 `offer.response` 中已有项（只带 `id`），再追加本应用的新回复项

**假设**：用户明确要求"暂且假设撤回的是最新一条消息"。不要实现多候选、时间窗排序、多义处理等复杂逻辑。

### 3.5 不处理的消息

- `parse_recall` 返回 `None` 且 `content` 为空 → `rewrite`
- 任何异常 → 用 try/except 兜住，记 ERROR 日志（含 `exc_info`），返回 `rewrite`（不要让应用崩溃，也不要 consume）

## 四、伪代码骨架

```python
from datetime import datetime, timedelta

from handwechat_gateway_sdk import Decision, Offer, ResponseItem

RECALL_SUFFIX_RE = re.compile(
    r'撤回[\s\u3000\u2005]*(?:了[\s\u3000\u2005]*)?(?:一|1)?[\s\u3000\u2005]*(?:条)?[\s\u3000\u2005]*消息[\s\u3000\u2005]*$'
)
QUOTE_CHARS = '"\'“”‘’'
BLANK_CHARS = ' \t\u3000\u2005\u200b\ufeff'
WINDOW_SECONDS = 130


def parse_recall(content: str) -> str | None:
    if not content:
        return None
    text = content.strip(BLANK_CHARS)
    m = RECALL_SUFFIX_RE.search(text)
    if not m:
        return None
    nick = text[:m.start()].strip(QUOTE_CHARS + BLANK_CHARS)
    return nick or None


class AntiRecallApp:
    def __init__(self, app_id, token):
        self.history: dict[str, list[MessageRecord]] = {}
        self.client = None

    def _prune(self, records: list[MessageRecord], now: datetime):
        cutoff = now - timedelta(seconds=WINDOW_SECONDS)
        while records and records[0].received_at < cutoff:
            records.pop(0)

    def _find_user_key(self, nick: str) -> str | None:
        if nick in self.history:
            return nick
        for k in self.history:
            if k in nick or nick in k:
                return k
        return None

    def handle(self, offer: Offer) -> Decision:
        try:
            now = datetime.now()
            content = (offer.content or "").strip()

            nick = parse_recall(content)
            if nick is not None:
                key = self._find_user_key(nick)
                if key is None:
                    log.warning("recall: no history for nick=%r", nick)
                    return Decision.rewrite()
                records = self.history[key]
                self._prune(records, now)
                if not records:
                    log.warning("recall: empty history nick=%r key=%r", nick, key)
                    return Decision.rewrite()
                rec = records.pop()
                log.info("recall: nick=%r key=%r -> %r", nick, key, rec.content)
                return Decision.consume(
                    response=[
                        *[
                            ResponseItem.keep(item.id)
                            for item in offer.response
                        ],
                        ResponseItem.new(
                            text=f"{nick} 撤回了消息：{rec.content}"
                        ),
                    ]
                )

            # 普通消息
            sender = offer.sender
            records = self.history.setdefault(sender, [])
            self._prune(records, now)
            records.append(MessageRecord(
                content=content,
                received_at=now,
                msg_id=str(offer.message_id),
            ))
            return Decision.rewrite()

        except Exception:
            log.exception("handle failed")
            return Decision.rewrite()
```

## 五、配置与部署

### 5.1 应用配置 `config.json`

```json
{
  "app_id": "anti-recall",
  "token": "anti-recall-token",
  "log_path": "data/logs/anti-recall.log"
}
```

### 5.2 网关注册（写入 README 的运维步骤）

在网关 `data/gateway_config.json` 的 `apps` 数组加入：

```json
{"id": "anti-recall", "name": "防撤回", "priority": 1,
 "token": "anti-recall-token", "timeout_ms": 500}
```

**`priority` 必须是全局最小**（如 1），保证本应用最先被问、能记录所有消息。数值不能与其他应用重复。

### 5.3 启动方式

`main.py` 读取 `config.json`，用 `GatewayClient` 连接，`on_offer` 绑定到 `handle`，`asyncio.run` 启动。捕获 `GatewayAuthError` 后打印原因并 `sys.exit(1)`。

## 六、必须注意的点

1. **`offer.sender` 与撤回提示中的昵称大概率不一致**。撤回提示里的昵称来自 OCR 文本（是群昵称、纯展示名、被引号包裹），而普通消息的 `offer.sender` 可能是 wxid 或备注名。因此：
   - `_find_user_key` 的模糊匹配（包含关系）**不是可选项，是必需项**；
   - 撤回分支的日志必须同时打印 `nick` 和匹配到的 `key`，上线后第一件事就是观察两者是否一致；
   - 若长期匹配不上，说明需要建立"昵称→sender"的映射表（二期，**本期不做**）。
2. **OCR 兼容**：所有引号处理走 `QUOTE_CHARS` 字符集 + `strip`，**不要用单一正则捕获昵称**。`RECALL_SUFFIX_RE` 只负责识别和剥离后缀。
3. **引号范围严格限定**：`QUOTE_CHARS` 只含 `"` `'` `“` `”` `‘` `’` 共 6 个字符（英文双引号/单引号各 1 个，中文双引号/单引号各 2 个）。**不要扩充**到全角、直角、法式、反引号等。
4. **必须最先被问**：`priority` 最小；普通消息处理必须 `rewrite`，否则截断其他应用。
5. **不持久化**，进程重启历史清空。README 明示。
6. **不实现多候选/歧义处理**，按用户要求"假设撤回最新一条"。
7. **`send` 的限制**：本方案用 `decision.consume(response=[...])` 走快路径，不需要主动 `send`。README 需说明：回复发往"当前活跃聊天"，若撤回瞬间活跃聊天已切换，回复可能落在别的群——网关限制，非应用 bug。
8. **OCR 错别字不处理**：若 OCR 把"撤回"识别成"撒回"、把昵称识别错字，本应用不做容错，由二期映射表解决。

## 七、测试要求

用 `pytest` + `freezegun` 写单元测试。**`parse_recall` 必须单独测试**，覆盖所有 OCR 变体。

### 7.1 `test_parse_recall.py`（专项）

| 输入 | 期望 `nick` |
| --- | --- |
| `“是你的益达”撤回了一条消息`（中文双引号） | `是你的益达` |
| `"是你的益达"撤回了一条消息`（英文双引号） | `是你的益达` |
| `‘是你的益达’撤回了一条消息`（中文单引号） | `是你的益达` |
| `'是你的益达'撤回了一条消息`（英文单引号） | `是你的益达` |
| `是你的益达撤回了一条消息`（无引号） | `是你的益达` |
| `“ 是你的益达 ”撤回了一条消息`（引号内空格） | `是你的益达` |
| `“是你的益达” 撤回了一条消息`（后缀前空格） | `是你的益达` |
| `“是你的益达”撤回了一条 消息`（后缀含空格） | `是你的益达` |
| `“是你的益达”撤回了消息`（OCR 漏"一条"） | `是你的益达` |
| `“是你的益达”撤回1条消息`（OCR"一"→"1"） | `是你的益达` |
| `撤回了一条消息`（无昵称） | `None` |
| `今天天气不错`（普通消息） | `None` |
| ``（空字符串） | `None` |
| `“”撤回了一条消息`（空引号） | `None` |

### 7.2 `test_handler.py`

| 用例 | 期望 |
| --- | --- |
| 普通消息 → rewrite，history 有 1 条 | rewrite，`len(history[sender]) == 1` |
| 同一用户连发 3 条 → 3 条都在 | rewrite ×3，列表长度 3 |
| 撤回提示 → consume，回复含最新一条内容 | `action == "consume"`，`response` 含最后一条 content |
| 撤回提示携带已有 response 项 | 已有项原样保留（只带 `id`），新回复追加在末尾 |
| 撤回后再撤回 → 第二次 rewrite（列表已空） | 第二次 `action == "rewrite"` |
| 超过 130 秒的消息在 prune 时被清理 | 冻结时间推进 131 秒后，列表为空 |
| 撤回提示的用户名无历史 → rewrite，不抛异常 | rewrite，日志有 WARNING |
| 撤回提示的用户名与 sender 不同但包含关系 → 能匹配 | consume 成功 |
| content 为空 → rewrite | rewrite |
| `handle` 内抛异常（mock） → rewrite | rewrite，不崩溃 |

### 7.3 `test_manual.md` 手工联调步骤

1. 启动网关 + 应用，确认 `/api/v1/gateway/status` 中 `apps[].connected == true`
2. 测试号在群里发一条消息，再撤回
3. 群内应收到 `{昵称} 撤回了消息：{原内容}`
4. 检查 `gateway.log` 的 `tried` / `consumed_by` 字段确认路由正确
5. 发送其他不相关消息，确认应用 `rewrites` 计数增长、`consumes` 只在撤回时增长
6. 检查应用日志中 `nick` 与 `key` 是否一致，记录到 README 的"已知观察"小节
7. **OCR 专项**：故意在消息里使用中文双引号/英文双引号/中文单引号/英文单引号各发一次撤回，验证四种都能正确解析

## 八、交付物

```
anti-recall-app/
├── README.md              # 安装、网关注册、启动、已知限制、昵称匹配观察、OCR 兼容说明
├── requirements.txt       # handwechat-gateway-sdk
├── config.json
├── main.py
├── anti_recall/
│   ├── __init__.py
│   ├── models.py          # MessageRecord
│   ├── parser.py          # parse_recall + 常量
│   ├── handler.py         # AntiRecallApp.handle
│   └── app.py             # 装配 GatewayClient
└── tests/
    ├── test_parse_recall.py
    ├── test_handler.py
    └── test_manual.md
```

## 九、验收标准

- [ ] `pytest tests/` 全部通过
- [ ] `parse_recall` 在 7.1 的 14 个用例上全部正确
- [ ] `handle()` 对所有输入都不抛异常，最差返回 `rewrite`
- [ ] 普通消息路径**只返回 rewrite**，绝不 consume
- [ ] 撤回路径返回 consume，`response` 中的文本严格为 `{nick} 撤回了消息：{content}`，`nick` 不含任何引号字符
- [ ] 撤回回复保留 `offer.response` 中已有项，不误删其他应用的回复
- [ ] 130 秒清理逻辑在两个入口都执行
- [ ] `QUOTE_CHARS` 严格只含 `"` `'` `“` `”` `‘` `’` 六个字符
- [ ] `priority` 在 README 中明确标注为"必须全局最小"
- [ ] README 写明：不持久化、断线期间消息丢失、`send` 可能发错群、昵称与 sender 可能不一致、OCR 错别字不处理

## 十、不要做的事

- 不要用单一正则捕获昵称——必须用"后缀正则 + 引号字符集 strip"两段式
- 不要扩充 `QUOTE_CHARS` 到全角、直角、法式、反引号等其它引号
- 不要实现多候选、时间窗排序、`list_all` / `skip_ambiguous` 等复杂策略
- 不要持久化历史
- 不要用 `send` 帧，统一用 `decision.consume(response=[...])`
- 不要对普通消息 `consume`
- 不要修改网关或 HandWeChat 的代码
- 不要建立"昵称→sender"映射表（二期再做）
- 不要为 OCR 错别字（如"撒回"）做容错（二期再做）