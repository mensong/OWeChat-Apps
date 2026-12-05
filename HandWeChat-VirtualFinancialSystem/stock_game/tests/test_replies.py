"""回复构造测试：保留已有 response 项并追加。"""
from __future__ import annotations

from handwechat_gateway_sdk import Decision, Offer

from stock_game.replies import (MAX_ITEMS, MAX_TEXT, build_response, consume,
                                consume_with_image)


def make_offer(existing: int = 1) -> Offer:
    return Offer.from_payload({
        "offer_id": "o1",
        "dispatch_id": "d1",
        "deadline_ms": 1000,
        "message": {"content": "行情", "sender": "张三",
                    "chat_title": "公司群(32)"},
        "response": [
            {"id": f"r{i}", "app": "other", "text": "已有回复"}
            for i in range(existing)
        ],
    })


def test_keeps_existing_items_and_appends():
    response = build_response(make_offer(2), ["新回复"])
    assert len(response) == 3
    assert [item.id for item in response[:2]] == ["r0", "r1"]
    assert response[0].text is None
    assert response[2].id == ""
    assert response[2].text == "新回复"


def test_none_and_empty_text():
    assert build_response(make_offer(), []) == ()
    decision = consume(make_offer(), [""])
    assert decision.action == "rewrite"
    assert decision.response is None


def test_multiple_lines_become_one_message():
    response = build_response(make_offer(0), ["第一行", "第二行", "第三行"])
    assert len(response) == 1
    assert response[0].text == "第一行\n第二行\n第三行"


def test_long_text_is_chunked():
    text = "行" * (MAX_TEXT * 2 + 500)
    response = build_response(make_offer(0), [text])
    assert len(response) == 3
    assert all(item.text is not None and len(item.text) <= MAX_TEXT
               for item in response)
    assert "".join(item.text for item in response) == text


def test_capacity_is_respected():
    offer = make_offer(MAX_ITEMS - 1)
    response = build_response(offer, ["一", "二", "三"])
    assert len(response) == MAX_ITEMS
    decision = consume(offer, ["一"])
    assert decision.action == "consume"

    full = make_offer(MAX_ITEMS)
    assert build_response(full, ["一"]) == ()
    assert consume(full, ["一"]).action == "rewrite"


def test_consume_with_image_keeps_existing_items():
    decision = consume_with_image(
        make_offer(1), ["行情"], b"fake-png-bytes", "index.png")
    assert decision.action == "consume"
    assert decision.response[0].id == "r0"
    assert decision.response[1].text == "行情"
    image_item = decision.response[2]
    assert image_item.text is None
    assert image_item.images[0].name == "index.png"
    assert image_item.images[0].data is not None


def test_consume_sets_pin():
    decision = consume(make_offer(), ["回复"], pin=True)
    assert isinstance(decision, Decision)
    assert decision.action == "consume"
    assert decision.pin is True
