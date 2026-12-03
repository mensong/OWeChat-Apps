# 微信群大富翁

把经典大富翁（Monopoly）做成微信群文字游戏：应用通过 HandWeChat 网关接入群消息，开局后用「置顶」接管当前群，玩家用指令掷骰、买地、建房、收租，直到只剩一位未破产的玩家。

- 独立进程，不修改 HandWeChat / 网关代码
- 28 格精简棋盘、人数可配置（默认 2~4）、起始资金 1500
- 文字状态卡 + 可选棋盘图
- 棋盘图为 8×8 单圈布局，单格 210px，卡片之间标注行进方向，27 与 0 首尾相邻
- 卡片内显示「主」标识的拥有者与当前站在该格的玩家；名称超过 4 个汉字或 8 个英文字符时用 `...` 截断
- 棋盘图为 1680×1680、256 色 PNG，约 80KB，适合手机微信收发
- 轮到某位玩家时，其所在卡片用金色描边、暖色底、顶部「轮到」标记和红色定位图钉高亮
- 掷骰后落在无主地、等待「买/过」时，会自动补发一张当前地图
- 支持断线重连、状态落盘、回合计时

## 目录

```text
monopoly/            应用代码
  board.py           28 格棋盘数据
  cards.py           机会 / 公益金牌组
  engine.py          规则引擎（纯逻辑，可单测）
  render.py          文字状态与 PNG 棋盘
  banner.py          启动字符画 LOGO 与启动信息
  session.py         指令解析、置顶、回合计时
  store.py           对局状态原子落盘
  __main__.py        入口
tests/               引擎与会话单测
scripts/fake_gateway.py  本地假网关，无需微信即可联调
vendor/              handwechat-gateway-sdk wheel
config.example.json  配置模板
gateway_app_config.json  网关登记片段
```

## 安装

需要 Python 3.11。

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

SDK 已放在 `vendor/`，不需要单独安装。若网关升级了协议，重新构建并替换该 wheel 即可：

```powershell
powershell -ExecutionPolicy Bypass -File ..\HandWeChat\packaging\PublishSDK.ps1
```

## 配置

复制模板并修改：

```bash
copy config.example.json config.json
```

| 字段 | 说明 |
| --- | --- |
| `gateway_url` | 网关地址，默认 `ws://127.0.0.1:8100/api/v1/gateway/ws/app`，实施时必须改成本机实际地址 |
| `app_id` / `token` | 必须与网关配置一致 |
| `hold_seconds` | 每次消费后的置顶时长，默认 600 秒，上限受网关 `max_hold_seconds` 约束 |
| `turn_timeout_seconds` | 单回合超时，0 表示关闭；默认 120 秒 |
| `remind_seconds` | 超时前多久提醒，默认 30 秒 |
| `start_money` | 起始资金，默认 1500 |
| `min_players` / `max_players` | 人数范围，默认 2~4；`max_players` 设为 0 表示不限人数 |
| `max_rounds` | 回合上限，默认 30；到期按总资产最高者获胜，0 表示不限制 |
| `board_image` | 是否发送棋盘图 |
| `board_font` | 中文字体路径，留空自动找 `msyh.ttc` / `simhei.ttf` 等 |
| `mention_players` | 回合提示是否带 `[@昵称]` |
| `database_url` | 基础数据服务地址，默认 `http://127.0.0.1:8101` |
| `database_token` | 数据服务 token，需与服务端 `apps[].token` 一致 |
| `reward_enabled` | 对局结束是否发放共享金币/魅力，默认开启 |
| `winner_coins` / `winner_charm` | 赢家奖励，默认 1000 金币 / 5 魅力 |
| `participant_coins` / `participant_charm` | 未破产的其他玩家奖励，默认 200 / 0 |
| `reward_timeout_seconds` | 奖励请求超时，默认 3 秒 |

## 共享金币/魅力奖励

对局结束（有人破产、达到回合上限或房主结束）后，服务会调用
`HandWeChat-Database` 的 `POST /api/v1/rewards`：

- 赢家获得 `winner_coins` / `winner_charm`，未破产的其他玩家获得
  `participant_coins` / `participant_charm`，破产玩家不发。
- 幂等键为 `monopoly:<群标题>:<开局时间>`，同一局重复结束不会重复发放。
- 奖励在后台线程发送；数据服务不可用时只记录警告日志，不影响对局结束。
- 关闭奖励把 `reward_enabled` 设为 `false`，或清空 `database_url`。


## 注册到网关

把 `gateway_app_config.json` 的内容加进 HandWeChat 的 `data/gateway_config.json` 的 `apps` 数组：

```json
{"id": "monopoly", "name": "大富翁", "priority": 20, "token": "monopoly-token",
 "timeout_ms": 800, "hold_seconds": 600, "can_rewrite": false,
 "rules": [
   {"keywords": ["大富翁"]},
   {"regex": "大\\s*富\\s*翁"},
   {"regex": "^\\s*(加|摇|买|过|完|保|卡|看|产|帮)\\s*[。，！？.!?]*\\s*$"},
   {"regex": "^\\s*(建|押|赎|契)\\s*\\S*\\s*[。，！？.!?]*\\s*$"}
 ]}
```

- 配置约 2 秒热加载，不需要重启网关。
- `can_rewrite` 保持 `false`：本应用只追加回复，不改写消息。
- `hello.rules` 上报「大富翁」和一字指令的匹配规则，用于开局、置顶过期后的续局与单字查询；对局期间靠置顶接收全部群消息。网关配置里的 `rules` 优先，修改后要同步到 `data/gateway_config.json`。

## 启动

```bash
.venv/Scripts/python.exe -m monopoly
```

指定配置或覆盖连接参数：

```bash
.venv/Scripts/python.exe -m monopoly --config config.json --url ws://127.0.0.1:8100/api/v1/gateway/ws/app
```

启动横幅只在控制台打印，内容为字符画 LOGO 与当前生效的配置（配置路径、网关、app_id、人数、节奏、棋盘图开关），随后显示「正在连接网关…」与连上后的当前群。重定向输出、或加 `--no-banner` 时不打印；设置 `NO_COLOR=1` 可关闭颜色。

```bash
.venv/Scripts/python.exe -m monopoly --no-banner
```

日志写入 `data/logs/monopoly.log`，对局状态写入 `data/games.json`（临时文件 + 原子替换）。

## 玩法与指令

1. 任意群成员发 `开始大富翁` 创建房间（发指令的人成为房主并自动加入）
2. 其他成员发 `加`，房主再发 `开始大富翁` 开局
3. 轮到谁，谁发 `摇`；落在无主地时可 `买` 或 `过`
4. 集齐同色组后可 `建 地块名`，第 5 栋为旅馆
5. 现金不足会自动卖房、抵押；仍不足则破产

| 场景 | 指令 |
| --- | --- |
| 房间 | `开始大富翁`（开房/房主开局）、`加`（加入）、`结束大富翁`（取消/结束，房主） |
| 回合 | `摇`、`买`、`过`（不买）、`建 [地块]`、`完`（结束回合） |
| 监狱 | `保`（保释）、`卡`（用出狱卡） |
| 资产 | `押 地块`、`赎 地块`、`看`、`产`（资产）、`契 地块` |
| 其他 | `帮`（帮助）、`结束大富翁`（房主结束对局） |

旧完整指令仍可用：`开始大富翁`、`加入`、`开始游戏`、`买地`、`不买`、`建房`、`结束回合`、`抵押`、`赎回`、`查看`、`资产`、`地契`、`帮助`、`结束大富翁`。

说明：

- 指令会去掉空格与全角符号；掷骰主命令为 `摇`，同时兼容 `骰子`、`般子`、`掷骰子`、`掷骰`（OCR 常把「骰子」识别成「般子」）
- 一字指令与开始/结束大富翁的匹配规则已写入 `hello.rules` 和 `gateway_app_config.json`；如果网关 `data/gateway_config.json` 里仍是旧规则，需要同步更新，否则未置顶时输入 `加`、`看` 等不会分发到应用
- 对局中非指令消息会 `rewrite` 放行给其他应用，不影响群聊机器人。
- 非当前玩家发指令会收到「还没轮到你」。
- 回合提示使用 `[@昵称]` 提及；需要在微信「设置 → 快捷键 → 发送消息」里把发送键设为 `Ctrl+Enter`，否则会按普通文本显示。

## 规则范围（核心规则）

已实现：买地、基础租金、垄断双倍租金、平均建造、旅馆、铁路/公用事业租金、机会与公益金、所得税/奢侈税、监狱（保释/出狱卡/第三回合 50）、抵押与赎回、自动清算破产、最后存活者获胜。

默认 30 回合上限：到达上限时按「现金 + 地产 + 建筑」总资产判定胜者，避免群内对局无限拖长；把 `max_rounds` 设为 0 可关闭。

按「核心规则」的约定，以下未实现：

- 无主地放弃购买后不拍卖，直接留在银行
- 不支持玩家间交易、出狱卡转让
- 不限制房屋与旅馆库存
- 破产清算由程序自动执行（卖房 → 抵押），不需要玩家逐项操作

聊天场景下不做「拍卖竞价」，避免一条消息引发多轮倒计时。

## 会话与置顶

网关的置顶是**全局唯一**的，因此：

- 同一时刻只能有一局，且只对开局的那个群生效；换群开新局会提示先结束当前对局
- HandWeChat 只读取当前打开的群，切换到别的群时对局暂停
- 置顶到期后对局暂停，发送含「大富翁」的消息（如「继续大富翁」）即可恢复
- 重启应用后，依据 `welcome.pin` 与 `context.chat_title` 恢复对局；置顶丢失时同样等待「继续大富翁」
- 单次回复文本上限 2000 字，超长内容自动分成多条

## 本地联调

不连微信也能跑通整套指令流：

```bash
.venv/Scripts/python.exe scripts/fake_gateway.py
```

内置剧本会依次发「开始大富翁、加、开始大富翁、摇……」并打印每一步的回复。加 `--interactive` 可手动输入：

```bash
.venv/Scripts/python.exe scripts/fake_gateway.py --interactive
```

输入格式为 `昵称:内容`，例如 `张三:摇`。

只有单个账号时，可把 `min_players` 临时设为 1，单人也能开局并推进回合（仅用于联调，正常玩法保持 2~4 人）。

生成棋盘图预览：

```bash
.venv/Scripts/python.exe scripts/fake_gateway.py --board
```

## 测试

```bash
.venv/Scripts/python.exe -m pytest -q
```

覆盖棋盘完整性、移动与过起点、垄断租金、房屋/铁路/公用事业租金、监狱三种出狱方式、平均建造、抵押、破产清算、机会与公益金、指令路由与置顶暂停恢复。

## 排查

| 现象 | 排查方向 |
| --- | --- |
| 收不到消息 | 网关 `apps[].connected` 是否为 true；`token`、`app_id` 是否一致；群是否在 `groups` 白名单 |
| 开局没反应 | 先发「开」创建房间；查看 `data/logs/monopoly.log` 与网关 `gateway.log` |
| 置顶不生效 | 是否被别的应用覆盖；是否切换了群；`hold_seconds` 是否为 0 |
| 回复重复 | 是否同时运行了多个应用实例（网关会顶掉旧连接，但旧实例仍在本地运行） |
| 棋盘图没发出 | 是否找到中文字体；日志里的「生成棋盘图失败」；确认未把 `board_image` 关掉 |
| 超时自动跳过 | 调整 `turn_timeout_seconds` / `remind_seconds`，或设为 0 关闭 |

## 预览

![棋盘预览](docs/board_preview.png)
