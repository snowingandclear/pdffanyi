"""Renderer 擦除掩码测试（保护插画、按单词框擦除）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from pdf_translate.renderer import Renderer  # noqa: E402


def _image_with_blocks(blocks, size=(120, 120)):
    arr = np.full((size[1], size[0], 3), 255, dtype=np.uint8)
    for (x0, y0, x1, y1), color in blocks:
        arr[y0:y1, x0:x1] = color
    return Image.fromarray(arr)


def test_erase_skips_protected_art_pixels():
    img = _image_with_blocks([((40, 40, 80, 80), (255, 0, 0))])
    renderer = Renderer(img, protect_regions=[(20, 20, 100, 100)])
    renderer.erase(20, 20, 100, 100)
    out = renderer.arr
    assert tuple(out[60, 60]) == (255, 0, 0)


def test_erase_without_protection_erases_block():
    img = _image_with_blocks([((40, 40, 80, 80), (255, 0, 0))])
    renderer = Renderer(img)
    renderer.erase(20, 20, 100, 100)
    out = renderer.arr
    assert tuple(out[60, 60]) == (255, 255, 255)


def test_erase_uses_word_boxes_not_whole_line():
    img = _image_with_blocks([
        ((20, 30, 40, 50), (0, 0, 0)),
        ((80, 30, 100, 50), (0, 0, 0)),
    ])
    renderer = Renderer(img)
    renderer.erase(
        10, 20, 110, 60,
        words=[("left", (20, 30, 20, 20), 100.0)],
    )
    out = renderer.arr
    assert tuple(out[40, 30]) == (255, 255, 255)
    assert tuple(out[40, 90]) == (0, 0, 0)
