"""语言检测便捷封装，实际实现见 languages.registry。"""

from languages.registry import LanguageRegistry

_DEFAULT = LanguageRegistry()


def detect(text):
    return _DEFAULT.detect(text)


def detect_lines(lines):
    return _DEFAULT.detect("".join(getattr(line, "text", "") for line in lines))
