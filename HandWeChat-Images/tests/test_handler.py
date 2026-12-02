# -*- coding: utf-8 -*-
"""ImageReplyApp 的行为测试。"""

import asyncio

from handwechat_gateway_sdk import Offer

from image_reply import handler as handler_module
from image_reply.handler import ImageReplyApp


def make_offer(content: str, dispatch_id: str = "d-1") -> Offer:
    return Offer(
        offer_id="o-1",
        dispatch_id=dispatch_id,
        pinned=False,
        deadline_ms=500,
        pin=None,
        content=content,
        sender="张三",
        message={"id": "1", "sender": "张三", "content": content},
    )


class FakePicker:
    def __init__(self, path):
        self.path = path

    def pick(self):
        return self.path


class FakeClient:
    def __init__(self):
        self.sent = []

    async def send(
        self,
        text,
        request_id="",
        dispatch_id="",
        image=None,
        image_name="image",
    ):
        self.sent.append((text, image, image_name, request_id))


def build_app(tmp_path, reply_text="看图", picker_path=None):
    app = ImageReplyApp(
        bot_names=["bot"],
        command="看图",
        reply_text=reply_text,
        picker=FakePicker(picker_path),
    )
    app.client = FakeClient()
    return app


def test_non_command_rewrites_without_sending(tmp_path):
    app = build_app(tmp_path)

    decision = app.handle(make_offer("你好"))

    assert decision.action == "rewrite"
    assert app.client.sent == []


def test_command_consumes_and_sends_image(tmp_path):
    image = tmp_path / "a.jpg"
    image.write_bytes(b"jpeg-bytes")

    async def case():
        app = build_app(tmp_path, picker_path=image)
        decision = app.handle(make_offer("@bot看图", dispatch_id="d-9"))
        await asyncio.gather(*handler_module._TASKS)
        return decision, app.client.sent

    decision, sent = asyncio.run(case())

    assert decision.action == "consume"
    assert sent == [("看图", b"jpeg-bytes", "image.jpg", "d-9")]


def test_empty_reply_text_sends_no_text(tmp_path):
    image = tmp_path / "a.png"
    image.write_bytes(b"png-bytes")

    async def case():
        app = build_app(tmp_path, reply_text="", picker_path=image)
        app.handle(make_offer("@bot 看图"))
        await asyncio.gather(*handler_module._TASKS)
        return app.client.sent

    assert asyncio.run(case()) == [("", b"png-bytes", "image.png", "d-1")]


def test_no_image_sends_nothing(tmp_path):
    async def case():
        app = build_app(tmp_path, picker_path=None)
        decision = app.handle(make_offer("@bot看图"))
        await asyncio.gather(*handler_module._TASKS)
        return decision, app.client.sent

    decision, sent = asyncio.run(case())

    assert decision.action == "consume"
    assert sent == []
