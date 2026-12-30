# -*- coding: utf-8 -*-
"""离线形近字混淆表。

数据由 ``scripts/build_glyph_confusions.py`` 从 zh-glyph-similarity 的
neighbors TSV 派生，运行时只读本地文件，不联网、不依赖 numpy。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

DEFAULT_DATA_PATH = Path(__file__).with_name("glyph_confusions.tsv")


class GlyphDataError(ValueError):
    """混淆表文件不可用或格式错误。"""


@lru_cache(maxsize=16)
def _load(
    path: str, mtime_ns: int, min_score: float, max_targets: int
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    table: dict[str, list[str]] = {}
    try:
        handle = open(path, encoding="utf-8")
    except OSError as exc:
        raise GlyphDataError(f"无法读取形近字表 {path}：{exc}") from exc
    with handle:
        for line_no, line in enumerate(handle, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 3:
                raise GlyphDataError(
                    f"形近字表 {path} 第 {line_no} 行格式错误"
                )
            char, target, score_text = parts
            if len(char) != 1 or len(target) != 1:
                raise GlyphDataError(
                    f"形近字表 {path} 第 {line_no} 行必须是单字符对"
                )
            try:
                score = float(score_text)
            except ValueError as exc:
                raise GlyphDataError(
                    f"形近字表 {path} 第 {line_no} 行分数不合法"
                ) from exc
            if score < min_score:
                continue
            targets = table.setdefault(char, [])
            if len(targets) >= max_targets:
                continue
            targets.append(target)
    return tuple(
        (char, tuple(targets)) for char, targets in table.items() if targets
    )


def load_glyph_confusions(
    path: str | Path | None = None,
    min_score: float = 0.87,
    max_targets: int = 3,
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """读取形近字表，按分数阈值和每字目标数过滤。

    返回 ``((源字符, (目标字符, ...)), ...)``，目标按分数从高到低排列。
    同一进程内按路径、mtime 和参数缓存。
    """

    data_path = Path(path) if path else DEFAULT_DATA_PATH
    try:
        mtime_ns = data_path.stat().st_mtime_ns
    except OSError as exc:
        raise GlyphDataError(f"无法读取形近字表 {data_path}：{exc}") from exc
    return _load(
        str(data_path.resolve()),
        mtime_ns,
        round(float(min_score), 4),
        int(max_targets),
    )
