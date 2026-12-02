# -*- coding: utf-8 -*-
"""从 zh-glyph-similarity 的 neighbors TSV 派生离线形近字表。

用法::

    python scripts/build_glyph_confusions.py --model-dir zh-glyph-similarity-model

数据来源：https://github.com/junwei940302/zh-glyph-similarity（数据 CC BY 4.0）。
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL_DIR = ROOT / "zh-glyph-similarity-model"
DEFAULT_OUTPUT = ROOT / "handwechat_dispatch" / "glyph_confusions.tsv"
NEIGHBORS_NAME = "neighbors_android_aosp_zh_tw_chamfer_st.tsv"
HEADER = (
    "# zh-glyph-similarity android_aosp_zh_tw_chamfer_st, data CC BY 4.0\n"
    "# https://github.com/junwei940302/zh-glyph-similarity\n"
    "# char\tneighbor\tscore\n"
)


def build(model_dir: Path, output: Path, min_score: float, top: int) -> None:
    source = model_dir / NEIGHBORS_NAME
    rows: dict[str, list[tuple[str, float]]] = {}
    with source.open(encoding="utf-8") as handle:
        for record in csv.DictReader(handle, delimiter="\t"):
            score = float(record["score"])
            if score < min_score:
                continue
            bucket = rows.setdefault(record["char"], [])
            if len(bucket) < top:
                bucket.append((record["neighbor"], score))

    with output.open("w", encoding="utf-8", newline="\r\n") as handle:
        handle.write(HEADER)
        for char in sorted(rows):
            for neighbor, score in rows[char]:
                handle.write(f"{char}\t{neighbor}\t{score:.4f}\n")

    total = sum(len(targets) for targets in rows.values())
    print(f"{output}: {len(rows)} chars, {total} rows")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", type=Path, default=DEFAULT_MODEL_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--min-score", type=float, default=0.80)
    parser.add_argument("--top", type=int, default=3)
    args = parser.parse_args()
    build(args.model_dir, args.output, args.min_score, args.top)


if __name__ == "__main__":
    main()
