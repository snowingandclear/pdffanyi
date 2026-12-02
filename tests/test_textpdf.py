"""可选中文本输出测试（用假 fitz 模块，无需安装 PyMuPDF）。"""
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pdf_translate import textpdf  # noqa: E402


class FakeRect:
    def __init__(self, seq):
        self.seq = tuple(seq)

    def __repr__(self):
        return f"FakeRect{self.seq}"


class FakePage:
    def __init__(self):
        self.redactions = []
        self.inserts = []
        self.fonts = []

    def add_redact_annot(self, rect):
        self.redactions.append(rect)

    def apply_redactions(self, **kwargs):
        pass

    def insert_font(self, fontname, fontfile):
        self.fonts.append((fontname, fontfile))

    def insert_textbox(self, rect, text, fontsize, fontname, color, align):
        if fontsize < 5:
            return -1
        self.inserts.append((rect, text, fontsize, fontname))
        return 1


class FakeDoc:
    def __init__(self):
        self.pages = [FakePage(), FakePage()]
        self.saved = None

    def __getitem__(self, idx):
        return self.pages[idx]

    def save(self, path, **kwargs):
        self.saved = path

    def close(self):
        pass


def test_write_text_pdf_redacts_and_inserts(monkeypatch, tmp_path):
    doc = FakeDoc()
    fitz = types.SimpleNamespace(
        open=lambda path: doc,
        Rect=FakeRect,
        PDF_REDACT_IMAGE_NONE=0,
    )
    monkeypatch.setitem(sys.modules, "fitz", fitz)

    pages = {
        1: [{"bbox": [10, 20, 100, 40], "text": "你好", "font_size": 12,
             "color": (0, 0, 0)}],
        2: [{"bbox": [5, 5, 50, 20], "text": "第二页", "font_size": 10,
             "color": (255, 0, 0)}],
    }
    output = tmp_path / "out.pdf"
    textpdf.write_text_pdf("in.pdf", str(output), pages, font_path="/tmp/font.ttc")

    assert doc.saved == str(output)
    assert len(doc.pages[0].redactions) == 1
    assert len(doc.pages[1].redactions) == 1
    assert doc.pages[0].inserts[0][1] == "你好"
    assert doc.pages[1].inserts[0][1] == "第二页"
    assert doc.pages[0].fonts[0][0] == "pdffanyi"


def test_insert_shrinks_font_when_box_too_small(monkeypatch):
    calls = []

    class TightPage:
        def insert_textbox(self, rect, text, fontsize, fontname, color, align):
            calls.append(fontsize)
            return -1 if fontsize > 6 else 1

    fitz = types.SimpleNamespace(Rect=FakeRect)
    monkeypatch.setitem(sys.modules, "fitz", fitz)
    ok = textpdf._insert(
        TightPage(), FakeRect([0, 0, 10, 10]), "long", "china-s", 12, (0, 0, 0)
    )
    assert ok is True
    assert calls[0] == 12 and calls[-1] == 6
