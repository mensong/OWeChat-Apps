"""回复构造测试：保留已有 response 项并追加。"""
from __future__ import annotations

from handwechat_gateway_sdk import Decision, Offer

from stock_game.replies import MAX_ITEMS, MAX_TEXT, build_response, consume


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


def test_consume_sets_pin():
    decision = consume(make_offer(), ["回复"], pin=True)
    assert isinstance(decision, Decision)
    assert decision.action == "consume"
    assert decision.pin is True
