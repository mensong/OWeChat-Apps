# -*- coding: utf-8 -*-
"""图片扫描与随机选择测试。"""

from image_reply.picker import ImagePicker


def make_picker(root, *, max_bytes=10 * 1024 * 1024, avoid_last=True):
    return ImagePicker(
        root=root,
        extensions=[".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"],
        max_bytes=max_bytes,
        avoid_last=avoid_last,
    )


def test_picks_only_supported_files_recursively(tmp_path, monkeypatch):
    (tmp_path / "a.jpg").write_bytes(b"a")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.png").write_bytes(b"b")
    (tmp_path / "c.txt").write_text("c", encoding="utf-8")
    (tmp_path / ".hidden.jpg").write_bytes(b"h")

    monkeypatch.setattr("image_reply.picker.random.choice", lambda items: items[0])

    chosen = make_picker(tmp_path).pick()

    assert chosen is not None
    assert chosen.name in {"a.jpg", "b.png"}


def test_skips_files_over_limit(tmp_path):
    (tmp_path / "small.jpg").write_bytes(b"1")
    (tmp_path / "big.gif").write_bytes(b"x" * 20)

    chosen = make_picker(tmp_path, max_bytes=10).pick()

    assert chosen is not None
    assert chosen.name == "small.jpg"


def test_count_matches_scan_rules(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"a")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.png").write_bytes(b"b")
    (tmp_path / "c.txt").write_text("c", encoding="utf-8")
    (tmp_path / ".hidden.jpg").write_bytes(b"h")
    (tmp_path / "big.gif").write_bytes(b"x" * 20)

    assert make_picker(tmp_path, max_bytes=10).count() == 2


def test_count_of_missing_directory_is_zero(tmp_path):
    assert make_picker(tmp_path / "missing").count() == 0


def test_missing_directory_returns_none(tmp_path):
    assert make_picker(tmp_path / "missing").pick() is None


def test_empty_directory_returns_none(tmp_path):
    assert make_picker(tmp_path).pick() is None


def test_avoids_consecutive_repeat(tmp_path):
    (tmp_path / "a.jpg").write_bytes(b"a")
    (tmp_path / "b.jpg").write_bytes(b"b")
    picker = make_picker(tmp_path)

    picks = [picker.pick() for _ in range(20)]

    assert all(path is not None for path in picks)
    for previous, current in zip(picks, picks[1:]):
        assert previous != current


def test_avoid_last_can_be_disabled(tmp_path, monkeypatch):
    (tmp_path / "a.jpg").write_bytes(b"a")
    (tmp_path / "b.jpg").write_bytes(b"b")
    monkeypatch.setattr("image_reply.picker.random.choice", lambda items: items[0])
    picker = make_picker(tmp_path, avoid_last=False)

    assert picker.pick() == picker.pick()
