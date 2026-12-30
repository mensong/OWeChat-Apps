# -*- coding: utf-8 -*-
"""设置控制台窗口标题。"""

from __future__ import annotations

import sys


def set_window_title(title: str) -> None:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetConsoleTitleW(title)
    else:
        sys.stdout.write(f"\033]0;{title}\007")
        sys.stdout.flush()
