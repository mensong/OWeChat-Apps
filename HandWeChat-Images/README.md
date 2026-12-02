# 微信看图（HandWeChat 网关应用）

运行在 HandWeChat 网关上的消息消费应用：群里收到 `@bot看图` 时，从配置的图片目录
（递归包含子目录）里随机挑一张图片，经网关发送回当前群。

- 只认带 `@` 且昵称与 `bot_names` 完全一致（忽略空白、兼容全角 `＠`）的 `看图`。
- 匹配成功先回 `consume`，再在后台选图并通过网关发送，避免扫目录/读图超过
  `offer.deadline_ms`。
- 没有可发送的图片时**不回复**。
- 候选多于一张时避免连续两次抽到同一张。

详细协议见 HandWeChat 仓库的《网关应用接入指南.md》。

## 目录结构

```
HandWeChat-Images/
├── README.md
├── requirements.txt
├── config.json
├── main.py
├── pytest.ini
├── images/                 # 默认图片目录，可配置到任意绝对路径
├── image_reply/
│   ├── __init__.py
│   ├── app.py              # 装配 GatewayClient
│   ├── banner.py           # 启动画面：字符画 LOGO + 运行参数
│   ├── command.py          # @机器人名看图 识别
│   ├── picker.py           # 递归扫描 + 随机选图
│   └── handler.py          # 匹配 → consume → 后台发送
└── tests/
    ├── test_app.py
    ├── test_command.py
    ├── test_handler.py
    ├── test_picker.py
    └── test_manual.md
```

## 安装

```bash
pip install -r requirements.txt
```

需要 protocol 2 版本 SDK（`handwechat-gateway-sdk>=2026.11.22`）；旧 SDK 的 `hello`
不带 `protocol: 2`，会被网关以 `4400` 关闭。

`handwechat-gateway-sdk` 尚未发布到包索引时，先在 HandWeChat 仓库构建并安装 wheel：

```bash
powershell -ExecutionPolicy Bypass -File packaging/PublishSDK.ps1
pip install dist\sdk\handwechat_gateway_sdk-<version>-py3-none-any.whl
```

## 配置

`config.json`：

```json
{
  "app_id": "images",
  "token": "images-token",
  "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
  "log_path": "data/logs/images.log",
  "image_dir": "D:/Work/CodexProjects/HandWeChat-Images/images",
  "bot_names": ["bot"],
  "command": "看图",
  "reply_text": "看图",
  "image_extensions": [".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"],
  "max_image_bytes": 10485760,
  "avoid_last": true
}
```

| 字段 | 说明 |
| --- | --- |
| `app_id` | 应用标识，必须与网关注册的 `id` 一致。 |
| `token` | 与网关注册的 `token` 一致。 |
| `url` | 网关 WebSocket 地址。**部署时必须改成实际地址**，`127.0.0.1` 只是开发默认值。 |
| `log_path` | 应用日志路径，目录不存在会自动创建。 |
| `image_dir` | 图片目录**绝对路径**，递归扫描子目录。 |
| `bot_names` | 机器人群昵称列表；只有 `@昵称` 与其中一项完全一致才响应。 |
| `command` | 命令词，默认 `看图`。 |
| `reply_text` | 随图片一起发送的文字；空字符串表示只发图片不带文字。 |
| `image_extensions` | 允许的图片扩展名，默认 PNG/JPEG/BMP/GIF/WebP。 |
| `max_image_bytes` | 单张图片大小上限，默认 10MB；超限图片会被跳过。 |
| `avoid_last` | 候选多于一张时是否避免连续抽到同一张，默认 `true`。 |

命令匹配会去掉内容里所有空白，并把 `＠` 归一成 `@`，所以 `@bot看图`、
`@bot 看图`、`＠bot　看图` 都能命中；`@bot看图书`、`@other看图`、不带 `@` 的
`看图` 都不会命中。

## 网关注册

在网关 `data/gateway_config.json` 的 `apps` 数组中加入：

```json
{"id": "images", "name": "看图", "priority": 50,
 "token": "images-token", "timeout_ms": 500, "groups": [],
 "can_rewrite": false}
```

- `groups` 为空表示所有群生效；只允许部分群时填入群标题。
- `can_rewrite` 保持 `false`：本应用不改写消息，也不需要编辑已有回复。
- 应用在 `hello` 中上报 `rules: [{"regex": "看\\s*图"}]` 做粗筛（容忍 OCR 在字符间插入空白），精确的 `@昵称` 匹配在应用侧完成。
- `timeout_ms` 可以保持较短，因为应用收到命令后会立即返回 `consume`。

## 启动

在项目根目录执行：

```bash
python main.py
```

启动时会先打印字符画 LOGO 与运行参数：app_id、网关地址、机器人昵称、命令、图片目录及
可发送图片数、日志路径、上报给网关的粗筛正则。控制台支持 ANSI 时带颜色，重定向到文件
或设置 `NO_COLOR` 时自动输出纯文本；同一份无色文案会追加到 `log_path`，便于回溯每次
启动时的配置。

图片数量在启动时按与选图相同的规则（递归、跳过隐藏文件、扩展名与大小上限）扫描一次，
目录很大时会多一次约 0.2 秒的扫描开销。

进程会被 `GatewayAuthError`（`4401` token 不匹配、`4404` 未注册/禁用）终止并以退出码 1
结束；其它断线由 SDK 自动重连。

## 测试

```bash
python -m pytest tests/
```

`tests/test_manual.md` 是手工联调步骤。

## 行为细节

- 每次命令都重新 `os.walk` 图片目录，新增/删除图片无需重启；隐藏文件和隐藏目录、
  不支持的扩展名、超过大小上限的文件都会被跳过。
- 选中后读取原始字节，经网关 multipart 转发；GIF 保留动画，PNG/JPEG/BMP 原样发送，
  WebP 由 HandWeChat 转成 PNG。
- 图片名固定为 `image<扩展名>`，避免中文文件名被网关清洗后丢失扩展名。
- 无图片时不发送任何内容，只记 INFO 日志。
- 发送结果通过 `on_send_result` 写入日志；发送异常不会影响应用继续处理后续命令。
