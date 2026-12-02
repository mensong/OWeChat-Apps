# -*- coding: utf-8 -*-
"""AntiRecallApp.handle 的行为测试。"""

import logging

from freezegun import freeze_time
from handwechat_gateway_sdk import Offer, ResponseItem

from anti_recall.handler import AntiRecallApp


def make_offer(
    content: str,
    sender: str = "张三",
    msg_id: str = "1",
    response: tuple[ResponseItem, ...] = (),
) -> Offer:
    return Offer(
        offer_id="o-1",
        dispatch_id="d-1",
        pinned=False,
        deadline_ms=500,
        pin=None,
        content=content,
        sender=sender,
        message={"id": msg_id, "sender": sender, "content": content},
        response=response,
    )


def test_ordinary_message_rewrites_and_records():
    app = AntiRecallApp()
    decision = app.handle(make_offer("你好", sender="张三"))
    assert decision.action == "rewrite"
    assert len(app.history["张三"]) == 1
    assert app.history["张三"][0].content == "你好"


def test_three_messages_are_all_kept():
    app = AntiRecallApp()
    for i, text in enumerate(["一", "二", "三"], 1):
        decision = app.handle(make_offer(text, sender="张三", msg_id=str(i)))
        assert decision.action == "rewrite"
    assert [r.content for r in app.history["张三"]] == ["一", "二", "三"]


def test_recall_replies_with_latest_content():
    app = AntiRecallApp()
    app.handle(make_offer("第一条", sender="张三"))
    app.handle(make_offer("最新一条", sender="张三"))

    decision = app.handle(make_offer("“张三”撤回了一条消息", sender="张三"))

    assert decision.action == "consume"
    assert [item.text for item in decision.response] == [
        "张三 撤回了消息：最新一条"
    ]
    assert [r.content for r in app.history["张三"]] == ["第一条"]


def test_recall_keeps_existing_response_items():
    app = AntiRecallApp()
    app.handle(make_offer("秘密", sender="张三"))
    existing = ResponseItem(id="r-1", app="fixer", text="已识别")

    decision = app.handle(
        make_offer("“张三”撤回了一条消息", sender="张三", response=(existing,))
    )

    assert decision.action == "consume"
    assert [item.id for item in decision.response] == ["r-1", ""]
    assert decision.response[1].text == "张三 撤回了消息：秘密"


def test_second_recall_rewrites_after_history_emptied():
    app = AntiRecallApp()
    app.handle(make_offer("唯一一条", sender="张三"))

    assert app.handle(make_offer("“张三”撤回了一条消息")).action == "consume"
    assert app.handle(make_offer("“张三”撤回了一条消息")).action == "rewrite"


@freeze_time("2026-11-21 10:00:00")
def test_records_pruned_after_130_seconds():
    app = AntiRecallApp()
    app.handle(make_offer("旧消息", sender="张三"))

    with freeze_time("2026-11-21 10:02:11"):
        decision = app.handle(make_offer("“张三”撤回了一条消息"))

    assert decision.action == "rewrite"
    assert app.history["张三"] == []


def test_unknown_nick_rewrites_with_warning(caplog):
    app = AntiRecallApp()
    with caplog.at_level(logging.WARNING, logger="anti_recall.handler"):
        decision = app.handle(
            make_offer("“陌生人”撤回了一条消息", sender="张三")
        )

    assert decision.action == "rewrite"
    assert any("陌生人" in record.getMessage() for record in caplog.records)


def test_nick_matches_sender_by_containment():
    app = AntiRecallApp()
    sender = "wxid_zhangsan_123"
    app.handle(make_offer("秘密", sender=sender))

    decision = app.handle(make_offer("“zhangsan”撤回了一条消息", sender=sender))

    assert decision.action == "consume"
    assert [item.text for item in decision.response] == [
        "zhangsan 撤回了消息：秘密"
    ]


def test_empty_content_rewrites():
    app = AntiRecallApp()
    assert app.handle(make_offer("", sender="张三")).action == "rewrite"
    assert app.history == {}


def test_exception_is_contained(monkeypatch):
    app = AntiRecallApp()

    def boom(_content):
        raise RuntimeError("boom")

    monkeypatch.setattr("anti_recall.handler.parse_recall", boom)
    assert app.handle(make_offer("你好", sender="张三")).action == "rewrite"


class FakeCoins:
    def __init__(self):
        self.awards = []
        self.penalties = []

    def submit_award(self, group, sender, content, now=None):
        self.awards.append((group, sender, content))

    def submit_penalty(self, group, sender, now=None):
        self.penalties.append((group, sender))


def test_ordinary_message_submits_award():
    coins = FakeCoins()
    app = AntiRecallApp(coins=coins, group_provider=lambda: "888 种田大队 (3)")

    app.handle(make_offer("你好", sender="张三"))

    assert coins.awards == [("888 种田大队 (3)", "张三", "你好")]


def test_recall_submits_penalty_for_matched_sender():
    coins = FakeCoins()
    app = AntiRecallApp(coins=coins, group_provider=lambda: "群")
    app.handle(make_offer("秘密", sender="wxid_zhangsan"))

    app.handle(make_offer("“zhangsan”撤回了一条消息",
                          sender="wxid_zhangsan"))

    assert coins.penalties == [("群", "wxid_zhangsan")]


def test_recall_without_history_has_no_penalty():
    coins = FakeCoins()
    app = AntiRecallApp(coins=coins, group_provider=lambda: "群")

    app.handle(make_offer("“陌生人”撤回了一条消息"))

    assert coins.penalties == []


def test_empty_group_is_passed_through():
    coins = FakeCoins()
    app = AntiRecallApp(coins=coins)

    app.handle(make_offer("你好", sender="张三"))

    assert coins.awards == [("", "张三", "你好")]


def test_group_provider_error_does_not_break_recall():
    def boom():
        raise RuntimeError("boom")

    app = AntiRecallApp(coins=FakeCoins(), group_provider=boom)
    app.handle(make_offer("秘密", sender="张三"))

    decision = app.handle(make_offer("“张三”撤回了一条消息", sender="张三"))

    assert decision.action == "consume"
    assert decision.response[-1].text == "张三 撤回了消息：秘密"
