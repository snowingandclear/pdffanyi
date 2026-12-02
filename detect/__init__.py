from detect.boilerplate import (
    compile_patterns,
    in_margin,
    is_page_number,
    matches_any,
)
from detect.language import detect, detect_lines

__all__ = [
    "compile_patterns",
    "in_margin",
    "is_page_number",
    "matches_any",
    "detect",
    "detect_lines",
]
