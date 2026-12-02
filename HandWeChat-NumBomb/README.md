# 微信群数字炸弹游戏（网关应用）

把线下“数字炸弹”游戏移植为微信群机器人游戏，基于
[HandWeChat 网关](../HandWeChat/网关应用接入指南.md) 的应用接入协议实现。

## 环境要求

- Python 3.10+（开发环境为 3.11.9）
- `pip install -r requirements.txt`（依赖 `handwechat-gateway-sdk`，仅依赖 `websockets`）
- SDK 版本需支持 `rules` 参数（`hello` 规则上报）；旧版 SDK 不上报规则，网关按兼容模式全匹配，退回轮传询问

## 网关注册

在网关的 `data/gateway_config.json` 的 `apps` 中登记本应用（priority 数值越小越先被询问）：

```json
{"id": "number-bomb", "name": "数字炸弹", "priority": 100, "token": "123456",
 "timeout_ms": 800, "hold_seconds": 720,
 "rules": [
   {"regex": "^启动数字炸弹$"}, {"regex": "^结束数字炸弹$"},
   {"regex": "^报名$"}, {"regex": "^取消报名$"},
   {"regex": "^开始$"}, {"regex": "^帮助$"},
   {"regex": "^报数\\s*\\d+$"}, {"regex": "^\\d+$"}
 ]}
```

`rules` 是网关侧匹配规则，配置热加载后立即生效，**优先于应用 `hello` 上报**，两边配一处即可。本应用已在 `hello` 里上报同一套规则（由引擎指令常量推导），网关只把「组命中 + 规则命中」的消息询问到本应用，避免无关消息轮传；升级前需确认网关已更新到支持规则匹配的版本。

`hold_seconds` 建议大于 `signup_timeout_seconds`（默认 600s），否则报名阶段置顶到期会失去优先询问权。

## 运行

```bash
python main.py
```

或

```bash
python -m numbomb --config config.json
```

配置见 `config.json`，所有键均有默认值（见 `numbomb/config.py`）：超时（`T_signup=600s`、`T_turn=60s`、`T_remind=30s`、`T_idle=900s`）、范围表（3~4 人 0~100、5~8 人 0~200、9~12 人 0~500、13 人及以上 0~1000）、惩罚池、发送重试次数等均为可配置项。

## 玩法指令

| 指令 | 阶段 | 效果 |
| --- | --- | --- |
| `启动数字炸弹` | IDLE | pin 置顶并进入报名阶段 |
| `报名` / `取消报名` | SIGNUP | 加入 / 退出本局 |
| `开始` | SIGNUP 且 ≥3 人 | 生成炸弹进入报数阶段 |
| 纯整数（或 `报数 50`） | PLAYING 且轮到自己 | 报数 |
| `帮助` | SIGNUP / PLAYING | 回复用法、当前阶段与已报名列表 |
| `结束数字炸弹` | 任意 | 强制结束 |

超时规则：报名阶段 10 分钟无有效指令自动结束；报数阶段当前玩家 60 秒未报数先提醒、再等 30 秒踢出游戏，由下一位继续报数（不公布炸弹），踢到仅剩 1 人时自动结束；另有 15 分钟全局空闲兜底清理。

特殊规则：范围不变式保证 `low ≤ 炸弹 ≤ high` 恒成立，因此范围收缩到只剩一个数时该数必为炸弹——此时下一位玩家不再报数，直接自动判负并回复“xxx 用户被 XXX 扔了一个炸弹炸死。游戏结束”（判负玩家同样接受惩罚）。

## 目录结构

```
numbomb/
  config.py    # 配置加载与校验、范围表查询
  messages.py  # 消息模板（@替代方案）
  engine.py    # 状态机：指令处理、报数、中雷结算、超时、统一结束
  router.py    # offer 决策适配：msgId 去重、decision 帧构造
  app.py       # 网关接入：send 帧重试、pin/unpin 落实、SDK 回调
  main.py      # 入口：配置、日志、连接
main.py        # 顶层启动脚本
config.json    # 默认配置
tests/         # pytest 测试（覆盖验收用例 1~15）
```

## 状态机与流程位置

- 状态机 `IDLE/SIGNUP/PLAYING` 与全部指令优先级：`numbomb/engine.py` 的 `GameEngine.dispatch`
- 启动/pin：`GameEngine.start`；报名：`join`/`quit`；开始：`begin`（范围生成 `config.range_max_for`）
- 报数与轮转：`GameEngine.guess`；中雷结算：`_settle_bomb`
- 统一结束 `endGame`：`GameEngine.end_game`（取消定时器 → unpin → 清状态 → 提示 → 日志）
- 超时：报名 `_on_signup_timeout`、报数链 `_turn_watch`（先提醒后踢出）、兜底 `_on_idle_timeout`
- 消息去重：`numbomb/router.py`（按 `message.id`，缺失时用 `dispatch_id`）

## 微信接入适配层说明（对应《网关应用接入指南.md》）

- **规则匹配（hello.rules）**：握手时上报 8 条规则——6 条 `^...$` 精确锚定指令（启动/结束/报名/取消报名/开始/帮助）+ `报数 N` + 纯整数，见 `numbomb/app.py` 的 `default_rules`（由引擎指令常量推导，避免两处漂移）。网关只把命中消息询问到本应用；IDLE 下多余的询问（如无关纯数字）由引擎按无改动 `rewrite` 放行。`allow_baosu_prefix=false` 时不报报数规则；`config.json` 的 `rules` 键可整体覆盖（设为 `null` 恢复内置默认，空列表会被配置校验拒绝）。升级后可查 `/api/v1/gateway/status` 的 `apps[].rules.mode` 应为 `rules`、`source` 为 `hello`（网关侧也配了 rules 时为 `config`）。
- 连接、握手、心跳、断线重连、关闭码处理全部由 SDK `GatewayClient` 完成，未直连 HandWeChat API。
- **发送**：所有回复走慢路径——先回 `consume`（不带 `reply`），再发 `send` 帧；按 `request_id` 对应回执，`final: failed` 时按配置重试（默认 3 次），入队失败转后台重试，均记日志。
- **pin/unpin**：协议中置顶只能通过 `decision` 帧表达。启动成功与游戏进行中的每次 consume → `pin=true`（实测网关对不带 `pin` 字段的 consume 不续期，与接入指南"consume → 续期"不符，应用侧显式续期保证长局不丢优先权）；offer 驱动的结束（强制结束、中雷）→ `consume + pin=false`。定时器驱动的结束（三种超时）没有 offer 可回，**无法主动 unpin**，依赖置顶 TTL 自动到期，日志中已注明。
- **@消息**：发送接口只支持纯文本，按需求用“请 {昵称}”替代 `@{昵称}`（模板句中引用直接用昵称，避免出现“请……请……”）。
- **消息去重**：`router.py` 按 `message.id`（缺失时 `dispatch_id`）缓存最近 1000 条，重复投递只处理一次并回无改动 `rewrite`。
- **重试**：decision 超时/断线由网关按无改动 `rewrite` 处理；应用侧 send 帧失败按回执重试；幂等性由 msgId 去重保证。

## 测试

```bash
python -m pytest tests -q
```

45 个用例全部通过，覆盖验收用例 1~15（含多群隔离、msgId 去重、pin 失败、超时链、重发重试）与 hello.rules 规则构造（默认推导、config 覆盖、正则锚定边界）。

## 已知问题与待确认事项

1. **群 ID 来源**：接入文档的 `offer.message` 没有 `groupId`/群 ID 字段（上游为 OCR 通道，只跟踪微信窗口当前聊天）。群隔离键采用网关上下文 `chat_title`（`welcome`/`chat_changed`/`upstream_state` 提供）；网关同一时刻只附属一个聊天，实际同时只有“一个群”。若未来网关在消息中携带群 ID，改 `NumBombApp.current_group_id` 一处即可。
2. **userId**：消息只有 `sender` 昵称，没有 userId。玩家唯一标识暂用昵称，昵称相同的两人会被视为同一玩家（OCR 无法区分时 `sender` 为“对方”，同理）。
3. **pin 无同步回执**：协议不返回置顶是否成功，启动流程的 `pin_app` 只能校验网关连接状态；若置顶被其他应用覆盖或 `hold_seconds=0`，游戏仍会进行（由本地超时兜底），无法在启动时提示“置顶失败”。
4. **定时器触发的结束无法主动 unpin**：协议仅支持在 `decision` 中置 `pin=false`。建议网关增加独立的 `unpin` 帧或允许 `send` 帧携带置顶指令。
5. **SIGNUP/IDLE 下的纯数字、无关消息**：按文档“忽略”处理（回无改动 `rewrite` 放行给其他应用），不提示“当前还在报名阶段”。
6. **restart 恢复**：状态为内存态，进程重启后游戏丢失；重启后按 `welcome.pin` 对账（无置顶且有进行中游戏时仅告警，等待本地超时兜底）。未实现持久化恢复。
7. **重复报名提示语**：`你已报名` 用第二人称，无法定位是哪位用户重复报名（消息无 userId）。
8. 模板措辞在文档基础上做了最小调整（`@{昵称}` → “请 {昵称}”，提醒消息合并双“请”），语义不变。
9. **hello.rules 含纯整数与报数规则**：正常游戏中置顶绕过规则，这两类规则只在置顶丢失/到期后游戏仍存活的窗口期起作用（`idle_timeout 900s` > `pin_hold 720s`，置顶到期后约 3 分钟；以及置顶失败、被其他应用覆盖的场景）。代价是未开局时群里发纯数字也会被询问到本应用，引擎按无改动 `rewrite` 放行。
