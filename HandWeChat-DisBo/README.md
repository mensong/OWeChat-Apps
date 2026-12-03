# 微信群骰子猜大小（网关应用）

把「骰子猜大小」做成微信群金币投注游戏：开局后进入 30 秒投注窗口，
玩家用 `大 100` / `小 200` 下注，窗口结束统一掷一颗骰子开奖，赢家
返还双倍本金，输家本金不退。金币与 WeChatBot、大富翁共用
[HandWeChat-Database](../HandWeChat-Database/README.md)。

## 环境要求

- Python 3.10+（开发环境 3.11.9）
- `pip install -r requirements.txt`
- 如果 SDK 尚未发布到包索引，先安装 HandWeChat 仓库构建的 wheel：
  `pip install ../HandWeChat/dist/sdk/handwechat_gateway_sdk-2026.11.30-py3-none-any.whl`
- 网关与上游 HandWeChat 已运行并绑定目标群
- 数据服务 `handwechat-database` 已运行（默认 `http://127.0.0.1:8101`）

## 数据服务登记

金币读写使用数据服务的公共经济 API（`economy` 权限）。在
`HandWeChat-Database/config.json` 的 `apps` 中增加本应用，然后重启
数据服务：

```json
{"id": "dice-game", "token": "<自定义令牌>", "scopes": ["economy"]}
```

把同一个令牌填入本应用 `config.json` 的 `database_token`。数据服务
不支持热加载，新增应用必须重启。

玩家首次下注时会由 `players/ensure` 自动创建，初始金币取数据服务的
`settings.initial_coins`。金币不足时提示玩家在群里发送「签到」领取。

## 网关注册

在网关管理页（`http://<网关地址>:8100/`）登记应用，或使用管理接口：

```bash
curl -X POST http://192.168.228.128:8100/api/v1/gateway/apps \
  -H "Content-Type: application/json" \
  -H "X-Admin-Token: <gateway-admin-token>" \
  -d '{
    "id": "dice-game",
    "name": "骰子猜大小",
    "priority": 20,
    "timeout_ms": 1500,
    "hold_seconds": 90,
    "can_rewrite": false
  }'
```

- 不传 `token` 时网关自动生成，**只在注册响应里返回一次**，填入本应用
  `config.json` 的 `token`。
- 不传 `rules` 时使用应用 `hello` 上报的规则；本应用默认上报
  `猜大小`、`结束骰子`、`帮助` 和投注格式。查余额、金币榜等指令由
  WeChatBot 提供，本应用不处理。
- `hold_seconds` 必须大于投注窗口（默认 30 秒），本应用默认 90 秒。
- `timeout_ms` 建议 1500：下注决策立即返回，钱包校验/扣款在后台任务里
  完成，不再占用网关决策时间；保留余量给开局、结束等同步回复。

## 配置

见 `config.example.json`，所有键都有默认值（`disbo/config.py`）：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `gateway_url` | `ws://127.0.0.1:8100/...` | 网关 WebSocket 地址 |
| `app_id` / `token` | `dice-game` / 空 | 网关注册得到的应用标识与令牌 |
| `database_url` / `database_token` | `http://127.0.0.1:8101` / 空 | 共享数据服务 |
| `database_timeout_seconds` | 0.5 | 钱包 HTTP 套接字超时；下注已在后台执行，不占用网关决策时间 |
| `bet_window_seconds` | 30 | 每轮投注窗口 |
| `late_bet_grace_seconds` | 10 | 最后 N 秒内下注把开奖倒计时重置为 N 秒；0 关闭 |
| `pin_hold_seconds` | 90 | 每次 `consume` 的置顶续期，必须大于投注窗口 |
| `min_bet` / `max_bet` | 1 / 500 | 单注金额范围 |
| `send_retry_attempts` / `send_retry_backoff_seconds` | 3 / 1.0 | 主动发送失败重试 |
| `seen_message_limit` | 1000 | 消息去重缓存条数 |
| `rules` | null | 覆盖 `hello.rules`；null 时使用内置规则 |

## 运行

```bash
python main.py
```

或：

```bash
python -m disbo --config config.json
```

启动后应用会连接网关并在日志中打印连接状态。微信里打开目标群、启动
网关监听，然后发送「猜大小」即可。

## 玩法指令

| 指令 | 行为 |
| --- | --- |
| `猜大小` | 开局，进入第 1 轮 30 秒投注并置顶 |
| `大 100` / `小 200` / `押大 50` | 下注；每人每轮一注，可改注 |
| `结束骰子` | 退还本轮未开奖本金并取消置顶 |
| `帮助` | 玩法说明 |
| 其他消息 | 置顶期间放行给下游应用 |

群内示例：

```text
用户A: 猜大小
机器人: 🎲 骰子猜大小开始！请在 30 秒内发送 [大 金额] 或 [小 金额] 下注（单注 1~500 金币）……
用户A: 大 100
机器人: ✅ 用户A 下注【大】100 金币。
用户B: 小 200
机器人: ✅ 用户B 下注【小】200 金币。
（30 秒到点）
机器人: 🎲 第 1 轮开奖：⚄ 5 点 → 【大】
        ✅ 用户A 押大 100 → +100
        ❌ 用户B 押小 200 → -200

        🎲 第 2 轮开始，30 秒内发送 [大 金额] 或 [小 金额] 下注（单注 1~500 金币）。
（第 2 轮无人下注，30 秒后）
机器人: 🕒 本轮无人下注，骰子游戏结束。
```

规则：单颗骰子 1~3 为小、4~6 为大；猜中赢 1 倍（开奖返还
`2×本金`），猜错本金不退。

## 目录结构

```text
disbo/
  config.py     # 配置加载与校验
  database.py   # 数据服务客户端 + 异步钱包（to_thread）
  messages.py   # 消息模板
  engine.py     # 状态机：轮次、下注/改注、定时开奖、退款、恢复
  router.py     # offer 去重 + decision 构造
  app.py        # SDK 接入、发送重试、pin/unpin、重连恢复
  main.py       # 入口、日志、启动横幅
tests/          # pytest：引擎、路由、配置、SDK 端到端
main.py         # 顶层启动脚本
config.json     # 默认配置
```

## 关键设计

- **置顶续期**：开局和游戏进行中的每次 `consume` 都显式带
  `pin=true, hold_seconds=90`。网关对不带 pin 的 `consume` 不续期，
  不显式续期会在 90 秒后失去优先询问权。
- **非阻塞日志与发送**：日志通过 `QueueHandler` 在独立线程写盘，避免
  控制台/磁盘 I/O 卡住事件循环；断线时消息进入待发队列，重连后补发，
  发送异常（含 `ConnectionClosedError`）不会再打断下注/开奖流程。
- **下注扣款**：下注决策不等待钱包——收到合法投注后立即回
  `consume + pin`，校验、扣款和确认消息由后台任务完成；本轮开奖会等待
  所有后台下注落账，慢钱包不会导致漏结算。下注即扣本金，改注按
  「新注 - 旧注」净额一次调整；余额不足由数据服务的原子校验拒绝，
  不会出现并发透支。
- **最后时刻下注**：本轮剩余不足 `late_bet_grace_seconds`（默认 10 秒）时，
  成功的下注/改注会把开奖倒计时重置为 10 秒并在回执里提示；连续晚注会连续重置。
- **开奖**：每轮一个 asyncio 定时任务，窗口结束掷骰、发结果、
  自动开下一轮；下一轮无人下注则结束。定时器驱动的结束没有 offer 可回，
  无法主动取消置顶，依赖 TTL 到期。
- **结束退款**：`结束骰子`、换群、置顶到期、进程优雅退出都会退还
  本轮未开奖本金。`Ctrl+C` 会走 `engine.shutdown()` 尝试退款；置顶到期
  时还会在群里发一条“连接中断、本金已退还”的提示。
- **立即撤销置顶**：无人下注、换群、优雅退出时主动发送协议 2 的可选
  `unpin` 帧，网关立即清除置顶，不再等 90 秒 TTL；旧网关会忽略该帧。
- **幂等**：下注、改注、发奖、退款都带数据服务幂等键（下注用
  `dispatch_id`，发奖/退款用 `round_id + 昵称哈希`），网关重发不会重复扣款。
- **会话绑定**：一次监听只服务一个会话。`chat_title` 比对前会去掉结尾的
  「括号 + 人数」再 trim，群人数变化不会误判换群。
- **重启恢复**：网关仍置顶但本地无对局时，从钱包重建状态并开一轮新投注，
  避免置顶期间的消息被吞掉。
- **发送者**：玩家身份使用上游 OCR 识别出的 `sender`。识别不到昵称时
  拒绝下注；OCR 把发送者识别成同一个人时，金币会合并到同一账户。

## 测试

```bash
python -X utf8 -m pytest tests -q
```

覆盖：投注解析、改注净额、余额不足、大小结算、无人下注、结束退款、
换群、置顶到期、重启恢复、路由去重、规则推导，以及假网关 + 真实 SDK
的端到端流程。

## 排障

| 现象 | 排查方向 |
| --- | --- |
| 收不到消息 | 网关注册的 `id`/`token` 是否一致；`rules` 是否命中；应用是否 connected |
| 下注提示金币服务不可用 | 数据服务是否运行；`database_token` 是否在 `apps` 里登记且含 `economy` |
| 金币不足但余额够 | 改注净额是否超过余额；数据服务是否被其他应用并发写 |
| 开奖后没有下一轮 | 看日志是否有开奖异常；确认 `_game.round` 已推进 |
| 置顶提前失效 | `pin_hold_seconds` 是否大于 `bet_window_seconds`；网关 `max_hold_seconds` 是否足够 |
