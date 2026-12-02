"""页眉/页脚/页码/水印等重复性内容的通用判定。"""

import re


def compile_patterns(patterns):
    compiled = []
    for pattern in patterns or []:
        try:
            compiled.append(re.compile(pattern, re.IGNORECASE))
        except re.error:
            continue
    return compiled


def matches_any(text, patterns):
    return any(p.search(text) for p in patterns or [])


def is_page_number(text, regex=None):
    if not regex:
        return False
    try:
        return bool(re.match(regex, text))
    except re.error:
        return False


def in_margin(center_y, page_h, header_ratio=0.07, footer_ratio=0.07):
    return (
        center_y <= page_h * header_ratio
        or center_y >= page_h * (1 - footer_ratio)
    )
