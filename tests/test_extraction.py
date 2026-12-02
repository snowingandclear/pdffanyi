"""数字 PDF 提取与路由测试（不依赖真实 PDF）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from extract.digital import DigitalExtractor  # noqa: E402
from extract.router import ExtractionRouter  # noqa: E402


class FakeRegion:
    def __init__(self, text, poly, score, words=None):
        self.text = text
        self.poly = poly
        self.score = score
        self.words = words or []
        xs = [p[0] for p in poly]
        ys = [p[1] for p in poly]
        self.x_min = int(min(xs))
        self.y_min = int(min(ys))
        self.x_max = int(max(xs))
        self.y_max = int(max(ys))
        self.width = self.x_max - self.x_min
        self.height = self.y_max - self.y_min


class FakePage:
    def __init__(self, text):
        self._text = text

    def get_text(self, mode):
        return {
            "blocks": [{
                "type": 0,
                "number": 0,
                "lines": [{
                    "bbox": (72, 72, 300, 90),
                    "dir": (1, 0),
                    "spans": [{
                        "text": self._text,
                        "size": 12,
                        "color": 0x112233,
                        "bbox": (72, 72, 300, 90),
                    }],
                }],
            }]
        }


class FakeDoc:
    def __init__(self, text):
        self.page = FakePage(text)

    def __getitem__(self, index):
        return self.page

    def close(self):
        pass


def test_digital_extract_scales_to_dpi(monkeypatch):
    monkeypatch.setattr("extract.digital.OCRRegion", FakeRegion)
    ext = DigitalExtractor()
    ext._open = lambda path: FakeDoc("Hello world")
    regions = ext.extract("x.pdf", 1, 144)  # 144dpi = 2x
    assert len(regions) == 1
    r = regions[0]
    assert r.text == "Hello world"
    assert r.x_min == 144 and r.y_min == 144
    assert r.font_size_pt == 12
    assert r.font_size == 24
    assert r.color == (0x11, 0x22, 0x33)
    assert r.source == "digital"


class FakeProfile:
    extraction = "auto"
    name = "test"

    def option(self, key, default=None):
        return {"min_digital_chars": 5}.get(key, default)


def _region(text):
    return FakeRegion(text, [[0, 0], [10, 0], [10, 10], [0, 10]], 100)


def test_router_auto_prefers_digital():
    router = ExtractionRouter(FakeProfile())
    router.digital.available = lambda: True
    router.digital.extract = lambda *a, **k: [_region("hello world")]
    router.ocr.extract = lambda *a, **k: [_region("ocr")]
    page = router.extract("x.pdf", 1, 144, png_path="p.png")
    assert page.source == "digital"


def test_router_auto_falls_back_to_ocr():
    router = ExtractionRouter(FakeProfile())
    router.digital.available = lambda: True
    router.digital.extract = lambda *a, **k: [_region("x")]
    router.ocr.extract = lambda *a, **k: [_region("ocr text")]
    page = router.extract("x.pdf", 1, 144, png_path="p.png")
    assert page.source == "ocr"


def test_router_digital_mode_without_text_raises():
    router = ExtractionRouter(FakeProfile(), mode="digital")
    router.digital.available = lambda: True
    router.digital.extract = lambda *a, **k: []
    try:
        router.extract("x.pdf", 1, 144, png_path="p.png")
    except RuntimeError as e:
        assert "文字层" in str(e)
    else:
        raise AssertionError("should raise")


def test_router_auto_uses_hybrid_for_sparse_text_with_images():
    router = ExtractionRouter(FakeProfile())
    router.digital.available = lambda: True
    router.digital.extract = lambda *a, **k: [_region("x")]
    router.image_text.image_boxes = lambda *a, **k: [(0, 0, 100, 100)]
    router.image_text.extract = lambda *a, **k: (
        [_region("image text here")], [(0, 0, 100, 100)]
    )
    router.ocr.extract = lambda *a, **k: [_region("full page")]
    page = router.extract("x.pdf", 1, 144, png_path="p.png")
    assert page.source == "hybrid"
    assert [r.text for r in page.regions] == ["image text here"]


def test_router_text_mode_disables_hybrid():
    router = ExtractionRouter(FakeProfile(), output_mode="text")
    router.digital.available = lambda: True
    router.digital.extract = lambda *a, **k: [_region("hello world")]
    router.image_text.image_boxes = lambda *a, **k: [(0, 0, 100, 100)]
    router.ocr.extract = lambda *a, **k: [_region("ocr")]
    page = router.extract("x.pdf", 1, 144, png_path="p.png")
    assert page.source == "digital"
