# 网关接入契约（stock-game）

## 握手

```json
{"type": "hello", "protocol": 2, "app_id": "stock-game",
 "token": "<STOCK_GAME_TOKEN>", "rules": [...]}
```

- `protocol` 必须是 2；`welcome.protocol` 不一致时 SDK 抛 `GatewayAuthError`。
- `rules` 必须合法；网关配置 `apps[].rules` 优先于 `hello.rules`。
- `can_rewrite: false`。

## offer

```json
{"type": "offer", "offer_id": "o-1", "dispatch_id": "d-1",
 "pinned": false, "deadline_ms": 800,
 "message": {"content": "行情", "sender": "张三"},
 "response": [{"id": "r1", "app": "other", "text": "已有回复"}]}
```

## decision

- 非炒股指令：`{"action": "rewrite"}`。
- 炒股指令：`consume`，并把 `offer.response` 中的每一项用
  `ResponseItem.keep(id)` 原样保留，再追加 `ResponseItem.new(text=...)`。

```python
existing = [ResponseItem.keep(item.id) for item in offer.response]
decision = Decision.consume(response=existing + [ResponseItem.new(text=text)])
```

禁止：

- 返回空 `response`；
- 修改或删除已有 response 项（`can_rewrite=false` 时整次改动会被忽略）；
- 传 `content` / `sender` / `extra`；
- 在 `on_offer` 中重试数据库或做长耗时计算。

## 限频与降级

- 每用户每群 1 秒 1 条；超限回一条提示，不中断连接。
- 数据库超时 1.5 秒，失败回“炒股服务暂不可用”，异常不冒泡到网关。
- 同一 `dispatch_id` 重放直接 `rewrite`，不重复成交。
- `行情` 和 `行情代码` 会在文本项后追加一个图片 response 项，图片为 PNG，
  单张不超过 1MB；生成或发送失败时降级为纯文本。

## 置顶

MVP 不置顶。二期若做“盯盘”：

- 置顶期间非炒股消息必须 `rewrite` 放行；
- 重连以 `welcome.pin` 恢复；
- 定时结束且无 offer 时发 `unpin`。

## 关闭码

| 关闭码 | 处理 |
| --- | --- |
| `4001` | 应用被移除：停止并告警（SDK 会重连，需要人工介入） |
| `4008` | 心跳/推送失败：直接重连（SDK 自动） |
| `4009` | 重复实例：停掉旧实例（部署脚本保证单实例） |
| `4400` | 检查 `protocol` 与 `rules` |
| `4401` | 检查 token |
| `4404` | 检查 `id` / `enabled` |
