# -*- coding: utf-8 -*-
"""命令行入口：run / test / check-config。"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
import sys

from handwechat_gateway_sdk import GatewayClient
from handwechat_gateway_sdk.client import GatewayAuthError

from .app import DispatchApp
from .banner import print_startup
from .config import ConfigStore, DispatchConfig, load_config
from .llm import LLMError, LLMNormalizer
from .memory import MemoryLink
from .normalize import ConfigError, NormalizeResult
from .window import set_window_title


def _default_config() -> str:
    for name in ("config.json", "config.example.json"):
        if Path(name).is_file():
            return name
    return "config.json"


def _setup_logging(level: str) -> logging.Logger:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    return logging.getLogger("handwechat_dispatch")


def _cmd_run(args: argparse.Namespace) -> int:
    logger = _setup_logging(args.log_level)
    # 先单独读一次，让横幅排在 ConfigStore 的「配置已加载」日志之前
    config = load_config(args.config)
    set_window_title(config.gateway.app_id)
    print_startup(config)
    store = ConfigStore(args.config, logger=logger)
    config = store.current()
    memory = MemoryLink(logger)
    client = GatewayClient(
        app_id=config.gateway.app_id,
        token=config.gateway.token,
        url=config.gateway.url,
        rules=[],
        reconnect_seconds=config.gateway.reconnect_seconds,
        logger=logger,
    )
    app = DispatchApp(
        store,
        logger=logger,
        memory=memory,
        context_getter=lambda: client.context,
    )
    client.on_offer = app.on_offer
    client.on_bot_reply = app.on_bot_reply
    logger.info(
        "连接网关 %s，app_id=%s", config.gateway.url, config.gateway.app_id
    )
    logger.info(
        "记忆 enabled=%s url=%s 写入=%s 上下文=%d条/%d字",
        config.memory.enabled,
        config.memory.base_url,
        config.memory.record,
        config.memory.context_messages,
        config.memory.context_chars,
    )
    if config.llm.enabled:
        timeout_ms = int(config.llm.timeout_seconds * 1000) + 5000
        logger.warning(
            "LLM 归一已启用：请确认网关给 dispatch 的 timeout_ms 大于 %.1fs"
            "（建议 %d），并同步放大 round_deadline_ms（建议 %d），"
            "否则模型调用会被网关超时截断",
            config.llm.timeout_seconds,
            timeout_ms,
            timeout_ms + 5000,
        )

    async def _serve() -> None:
        try:
            await client.run()
        finally:
            await app.close()

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        logger.info("已停止")
    except GatewayAuthError as exc:
        logger.error("连接被拒绝：%s", exc)
        return 2
    return 0


def _result_payload(result: NormalizeResult) -> dict:
    return {
        "input": result.raw,
        "output": result.content,
        "changed": result.changed,
        "reason": result.reason,
        "command": result.command,
        "alias": result.alias,
        "mention": result.mention,
        "addressed": result.addressed,
        "addressed_to_bot": result.addressed_to_bot,
    }


async def _test_with_llm(config: DispatchConfig, inputs: list[str]) -> int:
    if not config.llm.enabled:
        print("配置未启用 llm，无法使用 --llm", file=sys.stderr)
        return 2
    normalizer = LLMNormalizer(config.llm)
    try:
        for text in inputs:
            result = config.normalizer.normalize(text)
            payload = _result_payload(result)
            body = result.body.strip()
            if (
                result.addressed_to_bot
                and result.command is None
                and body
            ):
                try:
                    rewrite = await normalizer.rewrite(body)
                except LLMError as exc:
                    payload["llm_error"] = str(exc)
                else:
                    if rewrite is not None:
                        content = "{} {}".format(
                            config.normalizer.mention.canonical_text,
                            rewrite.content,
                        )
                        payload.update(
                            output=content,
                            changed=content != text,
                            reason="llm",
                            command=rewrite.command,
                        )
                        payload["llm"] = rewrite.to_extra()
            print(json.dumps(payload, ensure_ascii=False))
    finally:
        await normalizer.close()
    return 0


def _cmd_test(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    if args.llm:
        return asyncio.run(_test_with_llm(config, args.inputs))
    for text in args.inputs:
        result = config.normalizer.normalize(text)
        print(json.dumps(_result_payload(result), ensure_ascii=False))
    return 0


def _cmd_check_config(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    normalizer = config.normalizer
    llm = config.llm
    llm_text = (
        f"on  model={llm.model}  commands={len(llm.commands)}"
        if llm.enabled
        else "off"
    )
    print(
        "OK  app_id={}  url={}  commands={}  aliases={}  regex_aliases={}  "
        "bot_names={}  canonical={}  llm={}  memory={}".format(
            config.gateway.app_id,
            config.gateway.url,
            normalizer.command_count,
            normalizer.configured_alias_count,
            normalizer.regex_alias_count,
            len(normalizer.mention.bot_names),
            normalizer.mention.canonical_text,
            llm_text,
            (
                "on  url={}".format(config.memory.base_url)
                if config.memory.enabled
                else "off"
            ),
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass

    parser = argparse.ArgumentParser(
        prog="handwechat_dispatch",
        description="HandWeChat 网关指令归一 / 派发应用",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="连接网关并运行")
    run_parser.add_argument("--config", default=None, help="配置文件路径")
    run_parser.add_argument(
        "--log-level", default="INFO", help="日志级别，默认 INFO"
    )
    run_parser.set_defaults(func=_cmd_run)

    test_parser = subparsers.add_parser("test", help="离线验证归一结果")
    test_parser.add_argument("inputs", nargs="+", help="待归一的消息内容")
    test_parser.add_argument("--config", default=None, help="配置文件路径")
    test_parser.add_argument(
        "--llm",
        action="store_true",
        help="本地规则未命中时实际调用模型",
    )
    test_parser.set_defaults(func=_cmd_test)

    check_parser = subparsers.add_parser("check-config", help="校验配置文件")
    check_parser.add_argument("--config", default=None, help="配置文件路径")
    check_parser.set_defaults(func=_cmd_check_config)

    args = parser.parse_args(argv)
    if getattr(args, "config", None) is None:
        args.config = _default_config()
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
