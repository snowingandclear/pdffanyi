"""数字 PDF 文字层提取（PyMuPDF）。

坐标统一换算到当前渲染 DPI 的像素空间，并保留原始 PDF 点坐标与字号，
供后续图片覆盖重绘或可选中文本 PDF 使用。
"""

from pdf_translate.ocr_engine import OCRRegion


def _rgb_from_int(value):
    value = int(value or 0)
    return ((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF)


def _is_vertical_bbox(bbox):
    x0, y0, x1, y1 = bbox
    return (y1 - y0) > (x1 - x0) * 1.5


class DigitalExtractor:
    """使用 PyMuPDF 的 get_text("dict") 提取文本行。"""

    def __init__(self):
        self._doc = None
        self._path = None

    @staticmethod
    def available():
        try:
            import fitz  # noqa: F401
            return True
        except ImportError:
            return False

    def _open(self, pdf_path):
        import fitz

        if self._doc is not None and self._path == pdf_path:
            return self._doc
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
        self._doc = fitz.open(pdf_path)
        self._path = pdf_path
        return self._doc

    def extract(self, pdf_path, page_no, dpi):
        """返回 OCRRegion 列表；无文字层返回空列表。

        page_no 从 1 开始。
        """
        try:
            doc = self._open(pdf_path)
        except Exception:
            return []
        try:
            page = doc[page_no - 1]
            data = page.get_text("dict")
        except Exception:
            return []
        scale = float(dpi) / 72.0
        regions = []
        for block in data.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                spans = line.get("spans") or []
                text = "".join(span.get("text", "") for span in spans).strip()
                if not text:
                    continue
                bbox_pt = line.get("bbox")
                if not bbox_pt and spans:
                    bbox_pt = spans[0].get("bbox")
                if not bbox_pt:
                    continue
                x0, y0, x1, y1 = bbox_pt
                poly = [
                    [x0 * scale, y0 * scale],
                    [x1 * scale, y0 * scale],
                    [x1 * scale, y1 * scale],
                    [x0 * scale, y1 * scale],
                ]
                font_size_pt = max(
                    (float(s.get("size") or 0) for s in spans), default=0.0
                )
                color = _rgb_from_int(spans[0].get("color")) if spans else (0, 0, 0)
                region = OCRRegion(text, poly, 100.0, words=[])
                region.source = "digital"
                region.font_size = font_size_pt * scale
                region.font_size_pt = font_size_pt
                region.color = color
                region.bbox_pt = tuple(bbox_pt)
                region.vertical = _is_vertical_bbox(bbox_pt)
                region.meta = {
                    "block_no": block.get("number"),
                    "line_dir": line.get("dir"),
                }
                regions.append(region)
        return regions

    def close(self):
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
        self._doc = None
        self._path = None
