# -*- coding: utf-8 -*-
"""HandWeChat 网关指令归一 / 派发应用。"""

from .llm import (
    IntentCommand,
    IntentSlot,
    LLMError,
    LLMNormalizer,
    LLMRewrite,
    LLMSettings,
)
from .normalize import (
    CommandRule,
    ConfigError,
    MentionOptions,
    NormalizeOptions,
    NormalizeResult,
    Normalizer,
)

__version__ = "0.1.0"

__all__ = [
    "CommandRule",
    "ConfigError",
    "IntentCommand",
    "IntentSlot",
    "LLMError",
    "LLMNormalizer",
    "LLMRewrite",
    "LLMSettings",
    "MentionOptions",
    "NormalizeOptions",
    "NormalizeResult",
    "Normalizer",
    "__version__",
]
