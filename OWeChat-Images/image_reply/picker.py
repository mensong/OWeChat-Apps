# -*- coding: utf-8 -*-
"""图片目录递归扫描与随机选择。"""

from __future__ import annotations

import logging
import os
import random
from collections.abc import Iterable
from pathlib import Path

log = logging.getLogger(__name__)


class ImagePicker:
    """每次调用都重新扫描目录，目录内容变化即时生效。"""

    def __init__(
        self,
        root: Path,
        extensions: Iterable[str],
        max_bytes: int,
        avoid_last: bool = True,
    ) -> None:
        self.root = Path(root)
        self.extensions = {
            ext.lower() if ext.startswith(".") else f".{ext.lower()}"
            for ext in extensions
        }
        self.max_bytes = max_bytes
        self.avoid_last = avoid_last
        self.last: Path | None = None

    def count(self) -> int:
        """统计可发送图片数量，规则与 pick() 一致。"""
        return len(self._scan())

    def pick(self) -> Path | None:
        candidates = self._scan()
        if not candidates:
            return None
        if (
            self.avoid_last
            and len(candidates) > 1
            and self.last in candidates
        ):
            candidates = [path for path in candidates if path != self.last]
        chosen = random.choice(candidates)
        self.last = chosen
        return chosen

    def _scan(self) -> list[Path]:
        if not self.root.is_dir():
            log.warning("图片目录不存在：%s", self.root)
            return []

        candidates: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [name for name in dirnames if not name.startswith(".")]
            for name in filenames:
                if name.startswith("."):
                    continue
                path = Path(dirpath) / name
                if path.suffix.lower() not in self.extensions:
                    continue
                try:
                    if path.stat().st_size > self.max_bytes:
                        continue
                except OSError:
                    continue
                candidates.append(path)
        return candidates
