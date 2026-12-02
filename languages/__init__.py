"""语言支持包。"""

from languages.registry import (
    LanguageRegistry,
    LanguageSpec,
    KANA_RE,
    HAN_RE,
    LATIN_RE,
    CJK_LATIN_RANGE,
)

__all__ = [
    "LanguageRegistry",
    "LanguageSpec",
    "KANA_RE",
    "HAN_RE",
    "LATIN_RE",
    "CJK_LATIN_RANGE",
]
