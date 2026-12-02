# 手工联调步骤

1. 启动网关与应用，确认 `GET http://127.0.0.1:8100/api/v1/gateway/status` 中
   `apps[]` 里 `id == "anti-recall"` 的 `connected` 为 `true`。
2. 测试号在群里发一条消息，再撤回。
3. 群内应收到 `{昵称} 撤回了消息：{原内容}`。
4. 检查 `data/logs/gateway.log` 的 `dispatch` 行，确认 `tried` 包含 `anti-recall`、
   `consumed_by` 为 `anti-recall`。
5. 发送其他不相关消息，确认应用 `rewrites` 计数增长，`consumes` 只在撤回时增长。
6. 检查应用日志 `data/logs/anti-recall.log` 里 `recall: nick=... key=...` 的
   `nick` 与 `key` 是否一致，并把观察结果记录到 README 的“已知观察”小节。
7. **OCR 专项**：分别用中文双引号、英文双引号、中文单引号、英文单引号各触发一次
   撤回提示，验证四种引号都能正确解析并回复。
