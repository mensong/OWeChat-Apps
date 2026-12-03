# -*- coding: utf-8 -*-
"""处理 @机器人看图 命令。"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from handwechat_gateway_sdk import Decision, Offer

from .command import is_command
from .picker import ImagePicker

log = logging.getLogger(__name__)

_TASKS: set[asyncio.Task] = set()


class ImageReplyApp:
    """先 consume 结束询问，再在后台选图并通过网关发送。"""

    def __init__(
        self,
        *,
        bot_names: Sequence[str],
        command: str,
        reply_text: str,
        picker: ImagePicker,
    ) -> None:
        self.bot_names = list(bot_names)
        self.command = command
        self.reply_text = reply_text
        self.picker = picker
        self.client = None

    def handle(self, offer: Offer) -> Decision:
        try:
            if not is_command(offer.content or "", self.bot_names, self.command):
                return Decision.rewrite()
            self._schedule_send(offer)
            return Decision.consume()
        except Exception:
            log.exception("处理 offer 失败 dispatch=%s", offer.dispatch_id)
            return Decision.rewrite()

    def on_send_result(self, result) -> None:
        log.info(
            "发送回执 request_id=%s part=%d/%d status=%s final=%s ok=%s error=%s",
            result.request_id,
            result.part_index,
            result.part_count,
            result.status,
            result.final,
            result.ok,
            result.error,
        )

    def _schedule_send(self, offer: Offer) -> None:
        task = asyncio.get_running_loop().create_task(self._send(offer))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)

    async def _send(self, offer: Offer) -> None:
        try:
            path = await asyncio.to_thread(self.picker.pick)
            if path is None:
                log.info(
                    "没有可发送的图片，本次不回复 dispatch=%s", offer.dispatch_id
                )
                return

            data = await asyncio.to_thread(path.read_bytes)
            name = f"image{path.suffix.lower()}" if path.suffix else "image"
            await self.client.send(
                self.reply_text,
                image=data,
                image_name=name,
                request_id=offer.dispatch_id,
                dispatch_id=offer.dispatch_id,
            )
            log.info(
                "已发送图片 path=%s size=%d dispatch=%s",
                path,
                len(data),
                offer.dispatch_id,
            )
        except Exception:
            log.exception("发送图片失败 dispatch=%s", offer.dispatch_id)
