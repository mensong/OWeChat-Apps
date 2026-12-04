# 数据库 API 契约（stock-game 使用）

所有接口 `Authorization: Bearer <token>`；`group` 传原始群标题，服务端规范化。
股票/公司接口成功返回 `{"ok": true, ...}`，失败返回
`{"ok": false, "error_code": "...", "message": "..."}`。

## 账户

```http
POST /api/v1/stock/accounts/ensure
{"group":"公司群(32)","name":"张三"}
```

返回 `player`（含 `coins`、`coin_cents`）、`positions`、`welcome_granted`、
`coin_rank`、`trades_today`。

```http
GET /api/v1/stock/accounts?group=公司群(32)&name=张三
GET /api/v1/stock/accounts?group=公司群(32)      # 不带 name 返回 accounts[]
```

## 交易

```http
POST /api/v1/stock/trades
{"group":"公司群(32)","name":"张三","code":"MOCK001","side":"buy",
 "qty":10,"price_cents":1050,"dispatch_id":"9f8c...",
 "idempotency_key":"stock:trade:公司群:9f8c...","ts":"2026-12-03T12:00:00+08:00"}
```

单事务：幂等校验 → 余额/持仓校验 → 更新 `coin_cents` 与 `stock_positions` →
写 `stock_trades`、`coin_ledger`（`stock_buy`/`stock_sell`）与
`stock_idempotency`。

返回：

```json
{"ok":true,
 "trade":{"side":"buy","qty":10,"price_cents":1050,"amount_cents":10500},
 "player":{"coins":1095,"coin_cents":109500},
 "position":{"code":"MOCK001","qty":10,"cost_cents":10500}}
```

公司股票（`C0001`）买入扣流通股，卖出回补流通股；流通股不足返回
`INSUFFICIENT_FLOAT`。

## 排行

```http
POST /api/v1/stock/ranks/snapshot
{"group":"公司群(32)","rows":[{"name":"张三","total_cents":125000}]}

GET /api/v1/stock/ranks?group=公司群(32)&limit=10
```

## 公司

```http
POST /api/v1/companies
{"group":"公司群(32)","owner":"张三","name":"云岭奶茶",
 "idempotency_key":"company:register:公司群:张三"}

GET  /api/v1/companies?group=公司群(32)
GET  /api/v1/companies/C0001?group=公司群(32)

POST /api/v1/companies/C0001/settle
{"group":"公司群(32)","date":"2026-12-03","profit_cents":2000,
 "idempotency_key":"company:settle:公司群:C0001:2026-12-03"}

POST /api/v1/companies/C0001/delist
{"group":"公司群(32)"}
```

- 注册：扣 500 金币（50000 分），公司现金 30000 分，老板 600 股，流通 400 股。
- 结算：同日重复调用返回第一次结果；分红/津贴/补亏写入流水；现金仍为负则退市。
- 退市：按最后价清算所有 `stock_positions`，写成交与流水，重复调用幂等。
- 公司视图包含 `market_cap_cents`、`shareholders`、`recent_results`。

## 错误码

| code | 含义 |
| --- | --- |
| `INSUFFICIENT_COINS` | 金币不足 |
| `INSUFFICIENT_POSITION` | 持仓不足 |
| `INSUFFICIENT_FLOAT` | 流通股不足 |
| `COMPANY_LIMIT` | 每群每人限 1 家 |
| `COMPANY_DELISTED` | 公司已退市 |
| `IDEMPOTENCY_CONFLICT` | 幂等键冲突，请求体不一致 |
| `INVALID_QTY` | 数量非法 |
| `UNKNOWN_CODE` | 股票/公司不存在 |
| `UNKNOWN_PLAYER` | 未开户 |
