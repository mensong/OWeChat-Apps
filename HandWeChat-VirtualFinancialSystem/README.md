# 虚拟金融系统（模拟炒股 × 虚拟公司）

微信群内使用 `handwechat-database` 金币买卖系统股票、注册与经营虚拟公司的下游应用。
纯模拟娱乐，不接真实行情与真实交易。

## 目录

```text
stock_game/            应用代码
  __main__.py          入口与后台任务
  config.py            配置加载与校验
  gateway_client 由 SDK 提供（vendor/）
  db_client.py         数据库唯一 HTTP 出口
  universe.py          系统股票池解析
  market.py            纯内存行情引擎（可复现）
  company.py           公司经营盈亏公式
  commands.py          指令解析
  session.py           指令路由、取价、调用数据库、回复
  replies.py           统一回复构造（保留已有 response 项）
  idempotency.py       幂等键规则
  rate_limit.py        1 秒 1 条限频
  tests/               单元与集成测试
docs/stock/            任务上下文文档
scripts/e2e.py         端到端联调脚本（真实 HTTP + 临时库）
vendor/                handwechat-gateway-sdk wheel
config.example.json    配置模板
universe.example.json  股票池样例
gateway_app_config.json 网关登记片段
```

## 安装

```bash
python -m venv --system-site-packages .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

SDK 在 `vendor/`，`requirements.txt` 直接引用本地 wheel，不需要联网。
K 线图使用 Pillow 绘制，默认使用系统中文字体（微软雅黑/黑体/宋体）。

## 配置

```bash
copy config.example.json config.json
copy universe.example.json universe.json
```

- `app_token` / `database_token`：本地调试可直接写在配置里；生产用环境变量
  `STOCK_GAME_TOKEN` / `STOCK_GAME_DB_TOKEN` 覆盖。
- `config.json` 中的 token 必须与数据库 `apps[]`（scope `stock`、`economy`）
  和网关登记一致。
- `universe_path`、`log_file` 相对配置文件所在目录解析。
- `market_state_path`：行情快照文件，默认 `data/market_state.json`。
- `market_save_interval_seconds`：快照保存间隔，默认 60 秒；正常退出时也会保存。

## 行情持久化

行情引擎默认把快照写入 `data/market_state.json`，每 60 秒和正常退出时保存，
启动时自动加载并继续。快照包含各群的最新价格、tick、日开盘价、指数、新闻
冲击和最近 60 个历史点；被强制杀死时最多丢失最近 60 秒的行情。

## 数据库

`HandWeChat-Database/config.json` 增加：

```json
{"id": "stock-game", "token": "stock-game-token",
 "scopes": ["stock", "economy"]}
```

启动数据库后 `/health` 会额外返回 `stock_positions`、`stock_trades`、
`companies`、`stock_welcome` 统计。

## 注册到网关

把 `gateway_app_config.json` 的内容加入 HandWeChat 的
`data/gateway_config.json` 的 `apps` 数组。要点：

- `can_rewrite: false`：只追加回复，不改写、不删除已有 response 项。
- `rules` 与 `stock_game/config.py` 的 `DEFAULT_RULES` 保持一致；
  网关配置优先于 `hello.rules`。
- `groups` 未配置时按网关默认行为向所有群询问，建议按实际群名限制。
- token 通过网关管理接口注册时生成，只返回一次。

## 启动

```bash
.venv/Scripts/python.exe -m stock_game --config config.json
```

或双击 `StartStockGame.bat`。启动顺序：数据库 → 网关 → stock-game。

## 指令

| 指令 | 说明 |
| --- | --- |
| `股票帮助` / `炒股帮助` / `金融帮助` | 查看全部指令与规则 |
| `行情` / `行情F001` | 指数/个股报价，并附带今日 K 线图（10 分钟蜡烛 + 灰色收盘价折线，每日 00:00 重置） |
| `买入F001-100` | 按市价加价 0.02% 成交 100 股 |
| `卖出C001-5` | 按市价减价 0.02% 成交 5 股；老板流通股不足时从固定股扣 |
| `清仓` | 一键卖出全部流通持仓（不动老板固定股） |
| `持仓` / `资产` | 持仓浮盈、总资产、金币排名 |
| `注册公司云岭奶茶1000` | 500~10000 金币注册虚拟公司，默认 500 |
| `公司列表` / `我的公司` / `公司详情C001` | 公司信息 |

首次发送任意炒股指令时自动开户，并发放 3000 金币启动资金（终身一次）。
指令中的空格可以省略，例如 `行情F001`、`买入F001-100`、`注册公司云岭奶茶1000`。

## 经济规则

- 金币内部按分（`coin_cents`）记账，对外展示整数或两位小数。
- 首次发送任意炒股指令自动开户，发放 3000 金币，幂等键
  `stock:welcome:<群>:<昵称>`，终身一次。
- 公司注册资金 500~10000 金币（默认 500）：固定消耗 200，其余进入公司现金；
  总股本 1000，老板 600、流通 400；每群每人限 1 家。
- 每小时独立经营：`基础(-20~40) + 行业(-15~15) + 事件(-30~30) - 成本(10)`，
  按注册资金的 5%/小时缩放（10000 本金约 ±500 金币/小时），日盈亏为 24 小时之和；
  70% 进公司现金、20% 分红、10% 津贴（亏损先扣现金，老板每日最多补当前
  金币的 10%，仍不足则破产退市）。股价小时限幅 ±2%，日累计 ±20%。
- 公司股票与系统股票共用买卖、持仓，并计入本群指数；公司股每 5 秒围绕基本面锚点波动，锚点由每小时结算重设。
- 老板卖出公司股票时优先卖流通持仓，不足部分自动从 600 股固定股扣，固定股转为流通股；两者都不足则卖出失败。`清仓` 只卖流通持仓，不动固定股。
- 系统股每 5 秒 tick，单 tick ±1.2%，日涨跌停 ±15%；买卖各 0.02% 手续费；每笔价格冲击按成交额比例，最高约 0.15%。
- 持仓/资产显示今日盈亏和持仓总盈亏；行情同时显示当日和近 1 分钟涨跌。
- 单笔成交额上限 5000 金币，单日 200 笔，每用户每群 1 秒 1 条。

## 测试

```bash
.venv/Scripts/python.exe -X utf8 -m pytest stock_game/tests -q
```

数据库侧：

```bash
cd ../HandWeChat-Database
python -X utf8 -m pytest tests -q
```

端到端（真实 HTTP + 临时 SQLite，自动加 `HandWeChat-Database` 到路径）：

```bash
.venv/Scripts/python.exe -X utf8 scripts/e2e.py
```
