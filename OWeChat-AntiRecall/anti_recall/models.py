# -*- coding: utf-8 -*-
"""应用内部的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class MessageRecord:
    """一条已记录消息。"""

    content: str
    received_at: datetime
    msg_id: str
