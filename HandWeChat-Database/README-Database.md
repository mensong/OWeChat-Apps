# HandWeChat 基础数据服务

把微信群应用共享的玩家身份、金币、魅力、流水与游戏状态集中到一处，通过 HTTP API
提供给 WeChatBot、大富翁以及其他应用读写。

```
WeChatBot ──┐
大富翁     ──┼── HTTP ──> handwechat-database ──> SQLite (data/handwechat.db)
其他应用   ──┘
```

## 特性

- 金币 / 魅力 / 流水 / 玩家档案的唯一写入方，避免多份数据不一致。
- 公共经济 API：查询、创建、加减金币、加减魅力、原子奖励、转账、排行、流水。
- 内部 RPC：WeChatBot 现有的 55 个 Store 方法可远程调用，整条指令共用一个事务。
- 每应用独立 token 与作用域（`economy` / `game` / `admin`）。
- 写接口支持幂等键，奖励重复调用不会重复发放。
- 魅力衰减在服务端统一结算，所有应用看到同一份数值。
- 仅使用 Python 标准库，无第三方运行时依赖。

## 目录

```text
handwechat_database/     服务代码
  __main__.py            入口
  config.py              配置加载与校验
  store.py               SQLite 持久化（由 WeChatBot/game/store.py 迁移）
  service.py             公共 API、内部 RPC、事务会话
  server.py              HTTP 路由与鉴权
  client.py              标准库客户端（其他应用可直接拷贝）
scripts/import_game_db.py  从 WeChatBot 的 game.db 迁移
tests/                   服务端测试
config.example.json      配置模板
StartServer.bat          Windows 启动脚本
```

## 快速开始

1. 复制配置并修改 token：

```bash
copy config.example.json config.json
```

`config.json` 里 `apps` 的 `token` 要与调用方一致，例如：

```json
{
  "id": "social-game",
  "token": "change-me-social-game",
  "scopes": ["game", "economy", "admin"]
}
```

2. 启动服务：

```bash
python -m handwechat_database --config config.json
```

或双击 `StartServer.bat`。默认监听 `127.0.0.1:8101`，数据库
`data/handwechat.db`，日志 `data/logs/database.log`。

3. 检查：

```bash
curl http://127.0.0.1:8101/health
```

返回玩家数、群数、流水条数等统计；健康检查不需要 token。

## 配置

| 字段 | 说明 |
| --- | --- |
| `host` | 监听地址，默认 `127.0.0.1`；跨机器部署改成 `0.0.0.0` 并加防火墙 |
| `port` | 端口，默认 `8101` |
| `db_path` | SQLite 路径，默认 `data/handwechat.db` |
| `log_dir` | 日志目录 |
| `busy_timeout_ms` | SQLite 忙等超时，默认 5000 |
| `tx_idle_seconds` | 内部事务会话空闲自动回滚时间，默认 15 秒 |
| `settings` | 首次建库写入的初始金币与魅力参数；已有库不会覆盖 |
| `apps` | 应用登记：`id`、`token`、`scopes` |

`settings` 字段：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `initial_coins` | 200 | 新玩家初始金币 |
| `charm_base` | 10 | 魅力基础值，衰减只作用于超出部分 |
| `charm_decay_period_days` | 7 | 衰减周期（天） |
| `charm_decay_rate` | 0.10 | 每个周期衰减比例 |

已经建库后，用管理接口修改：

```bash
curl -X PUT http://127.0.0.1:8101/api/v1/admin/settings \
  -H "Authorization: Bearer <admin-token>" \
  -H "Content-Type: application/json" \
  -d "{\"charm_base\": 1000}"
```

## 鉴权

所有接口（除 `/health`）都要带：

```
Authorization: Bearer <token>
```

`apps[].scopes`：

- `economy`：公共经济 API（查询、加减金币/魅力、奖励、转账、排行、流水）。
- `game`：内部 RPC 与事务会话（WeChatBot 使用）。
- `admin`：管理接口（设置、加扣、删除玩家等）。
- `stock`：股票交易、持仓、排行与虚拟公司接口（stock-game 使用）。

token 使用 `hmac.compare_digest` 比较；不要多个应用共用同一个 token。

## 公共 API

### 查询玩家

```bash
curl "http://127.0.0.1:8101/api/v1/players?group=888%E7%A7%8D%E7%94%B0%E5%A4%A7%E9%98%9F&name=%E5%BC%A0%E4%B8%89" \
  -H "Authorization: Bearer <token>"
```

- `group` 传原始群标题即可，服务端会去掉空格、成员数并做 NFKC 规范化。
- `name` 传昵称。
- 不带 `name` 时返回该群全部玩家。
- 可选 `now` 用于测试/回放，格式为 ISO 时间，例如
  `2026-11-30T12:00:00%2B08:00`。

响应：

```json
{"player": {"group_key": "888种田大队", "name": "张三", "coins": 200,
            "charm": 10.0, "charm_anchor": "2026-11-30T12:00:00+08:00", ...}}
```

### 创建玩家（不存在时）

```bash
curl -X POST http://127.0.0.1:8101/api/v1/players/ensure \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"group":"888种田大队","name":"张三"}'
```

### 加减金币

```bash
curl -X POST http://127.0.0.1:8101/api/v1/coins/adjust \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"group":"888种田大队","name":"张三","delta":500,
       "reason":"monopoly_win","idempotency_key":"monopoly:888种田大队:g1:win"}'
```

- `delta` 非 0；扣到负数返回 400。
- `idempotency_key` 可选；同一个 key + 同样金额重复请求返回第一次的余额。
- 写流水时记录来源 `app_id`。

### 加减魅力

```bash
curl -X POST http://127.0.0.1:8101/api/v1/charm/adjust \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"group":"888种田大队","name":"张三","delta":5,
       "reason":"monopoly_win","idempotency_key":"monopoly:888种田大队:g1:charm"}'
```

- 服务端先结算衰减，再加/减，最低为 0。
- 正数会累计到 `total_charm_gained`。

### 原子奖励（推荐给游戏结果使用）

```bash
curl -X POST http://127.0.0.1:8101/api/v1/rewards \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"group":"888种田大队","name":"张三",
       "coins":1000,"charm":5,
       "reason":"monopoly","idempotency_key":"monopoly:888种田大队:g1:win"}'
```

- `idempotency_key` 必填，且同一 key 的请求体必须一致，否则 409。
- 玩家不存在时自动创建。
- 金币和魅力在同一事务里完成。

### 转账

```bash
curl -X POST http://127.0.0.1:8101/api/v1/transfers \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"group":"888种田大队","from":"张三","to":"李四",
       "amount":100,"reason":"gift"}'
```

服务端只做原子扣加，手续费/每日额度由调用方自行计算。

### 排行

```bash
curl "http://127.0.0.1:8101/api/v1/ranks?group=888%E7%A7%8D%E7%94%B0%E5%A4%A7%E9%98%9F&metric=coins&limit=10"
```

- `metric`：`coins` / `charm`。
- `active_only` 默认 `true`，只统计已签到且非影子玩家；传 `false` 查全部。
- 魅力排行返回前会先结算衰减。

### 流水

```bash
curl "http://127.0.0.1:8101/api/v1/ledger?group=888%E7%A7%8D%E7%94%B0%E5%A4%A7%E9%98%9F&name=%E5%BC%A0%E4%B8%89&kind=coins&limit=50"
```

- `kind`：`coins` / `charm`。
- 返回按 id 倒序，含 `app_id`、`reason`、`balance_after`。
- `since` / `until`：可选 ISO 时间，左闭右开。
- `actor_only=true`：只返回该玩家作为 `actor` 的余额变化；默认 `false` 也会返回
  对方视角的转账/礼物记录。

### 流水总结

```bash
curl "http://127.0.0.1:8101/api/v1/ledger/summary?group=888%E7%A7%8D%E7%94%B0%E5%A4%A7%E9%98%9F&name=%E5%BC%A0%E4%B8%89&kind=coins&since=2026-11-30T00:00:00%2B08:00"
```

- `kind`：`coins` / `charm`；`actor_only` 默认 `true`。
- 返回 `count`、`income`、`expense`、`net`、`first_ts`、`last_ts`；
  `reasons` 按金额绝对值排序，`apps` 按来源应用聚合。
- `name` 可省略，省略时返回整群汇总。

## 股票与虚拟公司接口

需要 `stock` scope（或 `admin`），成功返回 `{"ok": true, ...}`，失败返回
`{"ok": false, "error_code": "...", "message": "..."}`。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/v1/stock/accounts/ensure` | 开户，返回金币/持仓/今日交易数 |
| GET | `/api/v1/stock/accounts` | 查询单个账户；不带 `name` 返回全群账户 |
| POST | `/api/v1/stock/trades` | 买卖，幂等键必填 |
| POST | `/api/v1/stock/ranks/snapshot` | 写入总资产快照 |
| GET | `/api/v1/stock/ranks` | 读取排行 |
| POST | `/api/v1/companies` | 注册公司（500 金币） |
| GET | `/api/v1/companies` | 公司列表 |
| GET | `/api/v1/companies/{code}` | 公司详情 |
| POST | `/api/v1/companies/{code}/settle` | 每日结算（同日幂等） |
| POST | `/api/v1/companies/{code}/delist` | 退市并清算持仓 |

公司股票（`C001`）与系统股票共用交易与持仓接口；买入扣流通股，卖出回补。
完整字段与错误码见 `HandWeChat-VirtualFinancialSystem/docs/stock/api-contract.md`。

## 内部接口（WeChatBot 使用）

`Store` 方法数量多，且每条指令需要共用一个事务，因此内部走白名单 RPC：

```text
POST /api/v1/internal/tx                    -> {"tx_id": "..."}
POST /api/v1/internal/call                  -> {"result": ...}
POST /api/v1/internal/tx/<id>/commit
POST /api/v1/internal/tx/<id>/rollback
```

调用示例：

```json
{"tx_id":"...","method":"adjust_coins",
 "args":["888种田大队","张三",100,"chat",null,"2026-11-30T12:00:00+08:00"]}
```

- 只能调用白名单内的方法，`close`、`transaction` 等不可远程调用。
- 内部接口的 `group` 参数必须是已规范化的 `group_key`（WeChatBot 的
  `GroupTracker` 已用 `normalize_title` 处理）；公共 API 才会自动规范化原始群标题。
- 不带 `tx_id` 时每个方法单独原子执行。
- 事务空闲超过 `tx_idle_seconds` 自动回滚；客户端异常时应调用 rollback。
- 其他应用不要使用内部接口，只用上面的公共 API。

## 数据表

| 表 | 说明 |
| --- | --- |
| `players` | 玩家档案：金币、魅力、奴隶、婚姻、签到、累计魅力等 |
| `coin_ledger` | 金币流水，新增 `app_id`、`idempotency_key` |
| `charm_ledger` | 魅力流水，字段与金币流水对齐 |
| `daily_counters` | 每日次数与额度 |
| `proposals` / `divorce_requests` | 求婚与退婚请求 |
| `red_packets` / `red_packet_grabs` | 每日红包与领取记录 |
| `gift_events` | 礼物事件与礼物榜 |
| `idempotency` | 公共写接口的幂等记录 |
| `settings` | 初始金币、魅力衰减参数 |
| `stock_positions` / `stock_trades` | 股票持仓与成交 |
| `stock_idempotency` | 股票/公司写接口幂等记录 |
| `stock_rank_snapshots` | 股票总资产排行快照 |
| `companies` / `company_period_results` | 虚拟公司与每小时结算结果 |
| `company_shareholders` / `company_events` | 公司股东与事件 |

`players.coin_cents` 以分为单位保存金币，`coins = floor(coin_cents/100)`；
旧库启动时自动 `coin_cents = coins * 100` 回填，可重复执行。

群标识沿用 WeChatBot 的 `normalize_title`：NFKC、去空白、去掉尾部 `(32)` /
`（32人）`。昵称只做首尾空白清理。

## 从 WeChatBot 迁移

先停 WeChatBot（或确认可以读取运行中的库；脚本使用 SQLite backup API，
会拿到包含 WAL 的一致性快照，不修改源库）：

```bash
python scripts/import_game_db.py \
  --source ../WeChatBot/data/game.db \
  --target data/handwechat.db \
  --game-config ../WeChatBot/config/game_config.json
```

脚本会：

1. 备份源库到目标路径；
2. 建新表、补 `app_id` / `idempotency_key` / `charm_ledger` 等字段；
3. 从 `game_config.json` 写入初始金币与衰减参数；
4. 校验每张表的行数以及金币/魅力总额。

输出 `校验通过` 后，启动数据服务，再修改 WeChatBot 的
`config/game_config.json`：

```json
"database_url": "http://127.0.0.1:8101",
"database_token": "change-me-social-game"
```

重启 WeChatBot。切换前建议停掉 WeChatBot 再跑一次迁移，避免「迁移完成」到
「WeChatBot 切换」之间产生的数据只留在旧库。旧的 `data/game.db` 保留为冷备份；
切换后不要双写。

模拟器（`python -m game.simulator`）使用独立的进程内数据库
`data/sim_game.db`，不会写共享数据。

## 大富翁接入

`HandWeChat-Monopoly/config.json`：

```json
"database_url": "http://127.0.0.1:8101",
"database_token": "monopoly-token",
"reward_enabled": true,
"winner_coins": 1000,
"winner_charm": 5.0,
"participant_coins": 200,
"participant_charm": 0.0
```

对局结束时按 `monopoly:<群>:<开局时间>` 生成幂等键：赢家拿
`winner_*`，未破产的其他玩家拿 `participant_*`；破产玩家不发。奖励在后台
线程发送，服务不可用时只记录日志，不影响对局结束。

## 部署与安全

- 默认只监听 `127.0.0.1`。跨机器部署时改 `host` 为 `0.0.0.0`，并在防火墙
  只放行调用方地址。
- 服务本身不提供 TLS；跨不可信网络时放在反向代理或内网之后。
- 每个应用独立 token；`admin` 权限只给管理端。
- SQLite 单写入者：事务尽量短，WeChatBot 的指令级事务是毫秒级；其他应用在
  同一时刻写金币可能短暂等待 `busy_timeout_ms`。
- 备份：停服后复制 `data/handwechat.db`（以及 `-wal`/`-shm`）或用 SQLite
  backup API；建议每天定时备份。

## 测试

```bash
python -X utf8 -m pytest tests -q
```

覆盖：鉴权、玩家创建/查询、金币与魅力增减、余额不足、幂等、原子奖励、
转账、事务提交/回滚、魅力衰减、排行、流水与流水总结、管理设置、HTTP 真实链路。
