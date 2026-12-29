# -*- coding: utf-8 -*-
"""后台压缩：阈值 + 静默期，失败退避，硬上限兜底。"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import threading
import time

from .config import CompressionSettings
from .llm import Summarizer
from .store import MemoryStore, parse_iso
from .text import render_message


class Compressor:
    def __init__(
        self,
        store: MemoryStore,
        settings: CompressionSettings,
        summarizer: Summarizer,
        logger: logging.Logger | None = None,
    ):
        self.store = store
        self.settings = settings
        self.summarizer = summarizer
        self.logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()

    def run(self, stop_event: threading.Event) -> None:
        next_tick = 0.0
        while not stop_event.is_set():
            now = time.monotonic()
            if now >= next_tick:
                try:
                    self.tick()
                except Exception:
                    self.logger.exception("记忆压缩巡检失败")
                next_tick = now + self.settings.tick_seconds
            wait = max(0.2, min(1.0, next_tick - time.monotonic()))
            stop_event.wait(wait)

    def tick(self) -> int:
        settings = self.settings
        if not settings.enabled:
            return 0
        now = datetime.now().astimezone()
        compressed = 0
        for stats in self.store.stats_all():
            if not self._should_compress(stats, now):
                continue
            if self.compress_chat(stats["chat"]):
                compressed += 1
        return compressed

    def compress_chat(self, chat: str, *, force: bool = False) -> bool:
        """压缩一个会话；返回是否至少完成了一轮摘要。"""

        settings = self.settings
        if not settings.enabled and not force:
            return False
        if not self._lock.acquire(blocking=False):
            self.logger.debug("压缩已在进行中，跳过 chat=%s", chat)
            return False
        try:
            compressed = False
            for _ in range(settings.max_rounds):
                stats = self.store.stats(chat)
                if not force and not self._over_threshold(stats):
                    break
                segment = self.store.compression_segment(
                    chat,
                    keep_recent=settings.keep_recent,
                    compress_batch=settings.compress_batch,
                )
                if not segment:
                    break
                summary = self._summarize(stats, segment)
                if not summary:
                    raise ValueError("模型返回空摘要")
                cut = self.store.apply_summary(
                    chat,
                    int(segment[-1]["id"]),
                    summary,
                )
                compressed = True
                remaining = self.store.stats(chat)
                self.logger.info(
                    "记忆压缩完成 chat=%s 压缩=%d 剩余=%d 摘要长度=%d",
                    chat,
                    cut,
                    remaining["count"],
                    len(summary),
                )
                if force:
                    break
                if not self._over_threshold(remaining):
                    break
            if compressed:
                self.store.clear_failure(chat)
            return compressed
        except Exception as exc:
            retry_at = (
                datetime.now().astimezone()
                + timedelta(seconds=settings.retry_seconds)
            ).isoformat(timespec="seconds")
            self.store.mark_failure(chat, retry_at)
            stats = self.store.stats(chat)
            self.logger.warning(
                "记忆压缩失败 chat=%s：%s；%.0fs 后重试",
                chat,
                exc,
                settings.retry_seconds,
            )
            if stats["count"] > settings.hard_max_messages:
                dropped = 0
                while stats["count"] > settings.hard_max_messages:
                    count = self.store.drop_oldest(
                        chat, settings.compress_batch
                    )
                    if count <= 0:
                        break
                    dropped += count
                    stats = self.store.stats(chat)
                if dropped:
                    self.logger.warning(
                        "记忆超过硬上限，丢弃最旧 %d 条 chat=%s",
                        dropped,
                        chat,
                    )
            return False
        finally:
            self._lock.release()

    def _summarize(self, stats: dict, segment: list[dict]) -> str:
        settings = self.settings
        transcript = "\n".join(
            render_message(message) for message in segment
        )
        prompt = (
            f"已有摘要：\n{stats['summary'] or '（无）'}\n\n"
            f"需要并入摘要的新对话：\n{transcript}"
        )
        system_prompt = (
            f"{settings.prompt}\n"
            f"摘要正文不超过 {settings.summary_max_chars} 字。"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]
        return self.summarizer.complete(
            messages,
            temperature=0.2,
            max_tokens=min(4000, max(600, settings.summary_max_chars * 2)),
        ).strip()

    def _should_compress(self, stats: dict, now: datetime) -> bool:
        settings = self.settings
        if stats["count"] <= 0:
            return False
        if not self._over_threshold(stats):
            return False
        if stats["count"] > settings.hard_max_messages:
            return True
        retry_at = parse_iso(stats.get("next_retry_at"))
        if retry_at is not None and retry_at > now:
            return False
        last_write = parse_iso(stats.get("last_write_at"))
        if last_write is not None:
            elapsed = (now - last_write).total_seconds()
            if elapsed < settings.quiet_seconds:
                return False
        return True

    def _over_threshold(self, stats: dict) -> bool:
        settings = self.settings
        return (
            stats["count"] > settings.max_messages
            or stats["chars"] > settings.max_context_chars
        )


def start_compressor(
    compressor: Compressor, logger: logging.Logger | None = None
) -> tuple[threading.Thread, threading.Event]:
    stop_event = threading.Event()
    thread = threading.Thread(
        target=compressor.run,
        args=(stop_event,),
        name="memory-compressor",
        daemon=True,
    )
    thread.start()
    if logger is not None:
        logger.info("压缩线程已启动")
    return thread, stop_event
