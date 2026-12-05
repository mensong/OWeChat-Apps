"""回复构造：保留已有 response 项后追加，唯一 Decision 出口。"""
from __future__ import annotations

from handwechat_gateway_sdk import Decision, ResponseImage, ResponseItem

MAX_ITEMS = 20
MAX_TEXT = 2000


def chunk_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    text = str(text or "")
    if not text:
        return []
    chunks: list[str] = []
    buffer = ""
    for line in text.splitlines():
        candidate = line if not buffer else f"{buffer}\n{line}"
        if len(candidate) <= limit:
            buffer = candidate
            continue
        if buffer:
            chunks.append(buffer)
            buffer = ""
        while len(line) > limit:
            chunks.append(line[:limit])
            line = line[limit:]
        buffer = line
    if buffer:
        chunks.append(buffer)
    return [c for c in chunks if c]


def build_response(offer, texts: list[str]) -> tuple[ResponseItem, ...]:
    existing = [ResponseItem.keep(item.id) for item in offer.response]
    capacity = MAX_ITEMS - len(existing)
    if capacity <= 0:
        return ()
    combined = "\n".join(text for text in texts if text)
    new_items: list[ResponseItem] = []
    for chunk in chunk_text(combined):
        if len(new_items) >= capacity:
            break
        new_items.append(ResponseItem.new(text=chunk))
    if not new_items:
        return ()
    return tuple(existing + new_items)


def consume(offer, texts: list[str], pin: bool | None = None,
            hold_seconds: float | None = None) -> Decision:
    response = build_response(offer, texts)
    if not response:
        return Decision.rewrite()
    return Decision.consume(response=response, pin=pin,
                            hold_seconds=hold_seconds)


def consume_with_image(offer, texts: list[str], image: bytes,
                       image_name: str) -> Decision:
    response = list(build_response(offer, texts))
    if image and len(response) < MAX_ITEMS:
        response.append(ResponseItem.new(
            images=(ResponseImage.from_bytes(image_name, image),)))
    if not response:
        return Decision.rewrite()
    return Decision.consume(response=response)
