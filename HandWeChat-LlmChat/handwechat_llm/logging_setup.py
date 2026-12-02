# -*- coding: utf-8 -*-
"""日志初始化。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import LoggingConfig

_HANDLER_MARK = "_llm_app_handler"
_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def setup_logging(config: LoggingConfig) -> logging.Logger:
    logger = logging.getLogger("handwechat_llm")
    logger.setLevel(logging.getLevelName(config.level))
    logger.propagate = False

    if any(getattr(handler, _HANDLER_MARK, False) for handler in logger.handlers):
        return logger

    formatter = logging.Formatter(_FORMAT)
    config.dir.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        config.dir / config.file,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    setattr(file_handler, _HANDLER_MARK, True)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    setattr(console_handler, _HANDLER_MARK, True)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger
