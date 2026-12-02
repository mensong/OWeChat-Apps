# 微信消息防撤回（HandWeChat 网关应用）

运行在 HandWeChat 网关上的消息消费应用：在内存中记录收到的每条消息；当网关推送
`“{昵称}”撤回了一条消息` 这类撤回提示时，回复被撤回消息的原始内容。

- 普通消息：记录后返回无改动 `rewrite`，交给后续应用处理；同时按配置给发送者加聊天金币。
- 撤回提示：返回 `consume`，通过 `response` 列表回复 `{昵称} 撤回了消息：{原内容}`，
  并按配置扣撤回惩罚金币。

详细协议见 HandWeChat 仓库的《网关应用接入指南.md》。

## 目录结构

```
anti-recall-app/
├── README.md
├── requirements.txt
├── config.json
├── main.py
├── pytest.ini
├── anti_recall/
│   ├── __init__.py
│   ├── models.py          # MessageRecord
│   ├── parser.py          # parse_recall + 常量
│   ├── coins.py           # 聊天金币与撤回惩罚
│   ├── wallet.py          # 数据服务客户端 + 本地每日额度
│   ├── handler.py         # AntiRecallApp.handle
│   ├── app.py             # 装配 GatewayClient
│   ├── banner.py          # 启动横幅
│   └── window.py          # 控制台窗口标题
└── tests/
    ├── test_parse_recall.py
    ├── test_handler.py
    ├── test_coins.py
    └── test_manual.md
```

## 安装

```bash
pip install -r requirements.txt
```

`handwechat-gateway-sdk` 尚未发布到包索引时，先在 HandWeChat 仓库构建并安装 wheel：

```bash
powershell -ExecutionPolicy Bypass -File packaging/PublishSDK.ps1
pip install dist\sdk\handwechat_gateway_sdk-<version>-py3-none-any.whl
```

本应用需要 protocol 2 的 SDK（`>= 2026.11.22`）；旧 SDK 会在握手时被网关以 `4400` 关闭。

## 配置

`config.json`：

```json
{
  "app_id": "anti-recall",
  "token": "anti-recall-token",
  "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
  "log_path": "data/logs/anti-recall.log",
  "database_url": "http://127.0.0.1:8101",
  "database_token": "anti-recall-token",
  "chat_coins_per_message": 10,
  "chat_coins_daily_cap": 1000,
  "recall_penalty_coins": 20,
  "chat_coins_db_path": "data/chat_coins.db"
}
```

| 字段 | 说明 |
| --- | --- |
| `app_id` | 应用标识，必须与网关注册的 `id` 一致。 |
| `token` | 与网关注册的 `token` 一致。 |
| `url` | 网关 WebSocket 地址。**部署时必须改成实际地址**，`127.0.0.1` 只是开发默认值。 |
| `log_path` | 应用日志路径，目录不存在会自动创建。 |
| `database_url` | `HandWeChat-Database` 地址；留空则关闭金币功能。 |
| `database_token` | 数据服务 token，需在服务端 `apps` 注册。 |
| `chat_coins_per_message` | 每条消息加多少金币；`0` 关闭聊天金币。 |
| `chat_coins_daily_cap` | 每人每日聊天金币上限；`0` 表示不设上限。 |
| `recall_penalty_coins` | 撤回一条消息扣多少金币；`0` 关闭惩罚。 |
| `chat_coins_db_path` | 本地每日额度库路径，默认 `data/chat_coins.db`。 |

应用在 `hello` 中上报 `rules: []`（全匹配），因为防撤回必须看到全部消息才能建立历史。

## 聊天金币与撤回惩罚

金币账户沿用 `HandWeChat-Database`（与 WeChatBot 共用同一份玩家数据），本应用只调用
公共经济 API（`economy` 权限）；每日已发额度记在本地 SQLite，进程重启不丢。

- 每条非空文本消息：`+chat_coins_per_message`，每人每日累计不超过
  `chat_coins_daily_cap`，封顶时只补零头。
- 撤回提示：按匹配到的历史发送者扣 `min(recall_penalty_coins, 当前余额)`，
  流水原因 `recall_penalty`；余额为 0 时不扣，不会出现负余额。
- 5 秒内相同内容（同群、同发送者）只加一次，防止 OCR 重复行刷币。
- 发送者为 `我` / `对方` / `未知` / 空、撤回提示本身、空内容（图片）都不加币。
- 群标识取网关推送的 `chat_title` 并做与游戏侧一致的规范化；启动初期还没拿到群标题时
  暂不加币，撤回惩罚同理。
- 金币操作在后台线程串行执行：数据服务不可用时只记 WARNING，不影响防撤回。

数据服务需要注册本应用（`HandWeChat-Database/config.json` 的 `apps`，生产环境同样要加）：

```json
{"id": "anti-recall", "token": "anti-recall-token", "scopes": ["economy"]}
```

`database_token` 必须与这里的 `token` 一致。

## 网关注册

在网关 `data/gateway_config.json` 的 `apps` 数组中加入：

```json
{"id": "anti-recall", "name": "防撤回", "priority": 1,
 "token": "anti-recall-token", "timeout_ms": 500}
```

> **`priority` 必须是全局最小值（例如 1），且不要与其他应用重复。**
> 防撤回需要最先被询问，才能记录所有消息；如果被优先级更高的应用 `consume`，
> 本应用将收不到那条消息，后续撤回时就无法还原。

## 启动

在项目根目录执行：

```bash
python main.py
```

启动时控制台会先打印字符画 LOGO 与启动信息（应用标识、网关地址、日志文件、
消息规则、启动时间）；首次连上网关后日志输出 `已连接网关 app_id=... state=...`。
同时控制台窗口标题会被设置为 `app_id`（如 `anti-recall`），多开应用时便于在
任务栏或 Windows Terminal 标签页中区分。

进程会被 `GatewayAuthError`（`4400` 协议版本/握手帧非法、`4401` token 不匹配、
`4404` 未注册/禁用）终止并以退出码 1 结束；其它断线由 SDK 自动重连。

## 测试

```bash
python -m pytest tests/
```

`tests/test_manual.md` 是手工联调步骤。

## 行为细节

- 历史按用户（`offer.sender`）分组，按时间升序保存在内存字典中，不持久化。
- 普通消息与撤回查询两个入口都会清理超过 **130 秒** 的记录。
- 撤回提示的昵称查找顺序：
  1. 精确匹配 `sender`；
  2. 遍历所有 key，取第一条 `key == nick`、`key` 包含 `nick` 或 `nick` 包含 `key` 的记录；
  3. 仍找不到则无改动 `rewrite` 并记 WARNING 日志。
- 命中后取该用户列表中最新一条消息，将其从列表弹出，并回复：
  `{nick} 撤回了消息：{rec.content}`。`nick` 已去除引号和空白。
- 只假设“撤回的是该用户最新一条消息”，不做多候选、时间窗排序等歧义处理。
- 所有异常都被捕获并记录 ERROR 日志，最差返回无改动 `rewrite`，不会让应用崩溃。

## OCR 兼容说明

消息内容来自 OCR，因此解析采用“宽松后缀正则 + 严格引号字符集 strip”两段式：

- `RECALL_SUFFIX_RE` 只负责识别并剥离后缀，兼容 `撤回了一条消息`、`撤回了消息`、
  `撤回1条消息`、`撤回了一条 消息` 等变体，并以 `$` 锚定，避免误判正文里的“撤回”。
- `QUOTE_CHARS` 严格只含 6 个字符：`"` `'` `“` `”` `‘` `’`，不处理全角、直角、
  法式引号或反引号。
- `BLANK_CHARS` 额外清理 OCR 常见的 `　`（全角空格）、` `、零宽空格
  `​` 与 BOM `﻿`。
- OCR 把“撤回”识别成“撒回”、或昵称识别出错别字时，本应用不做容错。

## 已知限制

- **不持久化**：进程重启后历史清空，重启前消息的撤回无法还原。
- **断线期间消息丢失**：网关只处理在线实时消息，不补发；断线期间的消息不会进入历史。
- **回复可能发错群**：`consume` 的 `response` 由网关发往“当前活跃聊天”。若撤回发生的瞬间
  活跃聊天已切换，回复可能落在别的群，这是网关限制，不是应用 bug。
- **昵称与 sender 大概率不一致**：撤回提示中的昵称是 OCR 出来的展示名，普通消息的
  `offer.sender` 可能是 wxid 或备注名。应用用精确匹配 + 包含关系模糊匹配兜底；若长期
  匹配不上，需要二期建立“昵称→sender”映射表（本期不实现）。
- **OCR 错别字不处理**（如“撒回”），同样留给二期。
- **只记录文本**：内容为空的 offer（如图片消息）直接 `rewrite`，不进入历史，也不加金币。
- **每日额度是本地状态**：`chat_coins_db_path` 里的 SQLite 只属于本机；多开本应用或
  多机部署会各记一份，上限不共享。
- **金币不补发**：数据服务不可用时只记 WARNING，该条消息的金币会丢失，不做重试。
- **撤回惩罚要求能匹配到历史**：超过 130 秒被清理、昵称匹配失败或发送者在忽略名单里时
  不扣金币。
- `dispatch_id` 仅用于排查，不作为长期存储键。

## 已知观察（上线后记录 nick 与 key 的匹配情况）

| 日期 | chat_title | nick | 匹配到的 key | 是否一致 | 备注 |
| --- | --- | --- | --- | --- | --- |
| 2026-11-23 | 测试群聊（3） | 是你的益达 | 是你的益达 | 是 | protocol 2 联调，回复内容正确 |

## 排查

- 应用端日志：`data/logs/anti-recall.log`，撤回链路会打印
  `recall: nick=... key=... -> '原内容'`。
- 网关状态：`GET http://127.0.0.1:8100/api/v1/gateway/status`
  - `apps[].connected`：是否连上；
  - `apps[].offers / consumes / rewrites`：是否收到询问、是否只在撤回时 consume；
  - `apps[].circuit_open`：是否熔断。
- 网关日志：`data/logs/gateway.log`，`dispatch` 行的 `tried` / `consumed_by` 可确认路由。
