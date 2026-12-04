"""可选版面检测后端：输出 figure/table/caption/formula 等区域。

阶段 2 默认关闭（Profile.layout_detector = none）。启用后：
- figure/table/caption/formula 内的文字不翻译、不重绘；
- 数字 PDF 可用 "pdf" 后端读取内嵌图片框；
- "docling" / "paddle" 为可选重依赖后端，未安装时自动回退阶段 1。

所有坐标统一为页面像素坐标（与 OCRRegion / Renderer 一致）。
"""

import sys
from dataclasses import dataclass

PROTECTED_LABELS = {
    "figure", "picture", "image", "table", "formula", "caption",
    "chart", "figure_group", "table_group",
}
class LayoutUnavailable(RuntimeError):
    """可选版面模型未安装/不可用。"""


@dataclass(frozen=True)
class LayoutBox:
    """版面区域（页面像素坐标）。"""

    label: str
    x0: float
    y0: float
    x1: float
    y1: float
    score: float = 1.0

    @property
    def bbox(self):
        return (self.x0, self.y0, self.x1, self.y1)

    @property
    def width(self):
        return self.x1 - self.x0

    @property
    def height(self):
        return self.y1 - self.y0

    @property
    def protected(self):
        return self.label.lower() in PROTECTED_LABELS


class LayoutDetector:
    """版面检测接口。detect 返回 LayoutBox 列表。"""

    name = "base"

    def available(self):
        return True

    def detect(self, img_arr, pdf_path=None, page_no=None, dpi=72):
        raise NotImplementedError

    def close(self):
        pass


class PdfLayoutDetector(LayoutDetector):
    """用 PyMuPDF 内嵌图片框作为 figure 区域（不引入新依赖）。"""

    name = "pdf"

    def __init__(self, min_area=40000, max_ratio=0.55):
        self.min_area = float(min_area)
        self.max_ratio = float(max_ratio)
        self._doc = None
        self._path = None

    def available(self):
        try:
            import fitz  # noqa: F401
        except Exception:
            return False
        return True

    def _open(self, pdf_path):
        import fitz

        if self._doc is not None and self._path == pdf_path:
            return self._doc
        self.close()
        self._doc = fitz.open(pdf_path)
        self._path = pdf_path
        return self._doc

    def detect(self, img_arr, pdf_path=None, page_no=None, dpi=72):
        if not pdf_path or not page_no:
            return []
        try:
            doc = self._open(pdf_path)
            page = doc[page_no - 1]
            infos = page.get_image_info(xrefs=True)
        except Exception:
            return []
        h, w = img_arr.shape[:2]
        page_area = max(h * w, 1)
        scale = float(dpi) / 72.0
        boxes = []
        for info in infos:
            rect = info.get("bbox")
            if not rect:
                continue
            try:
                x0, y0, x1, y1 = [float(v) for v in rect]
            except (TypeError, ValueError):
                continue
            x0, y0 = max(x0 * scale, 0), max(y0 * scale, 0)
            x1, y1 = min(x1 * scale, w), min(y1 * scale, h)
            if x1 <= x0 or y1 <= y0:
                continue
            area = (x1 - x0) * (y1 - y0)
            if area < self.min_area or area > page_area * self.max_ratio:
                continue
            boxes.append(LayoutBox("figure", x0, y0, x1, y1))
        return boxes

    def close(self):
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
        self._doc = None
        self._path = None


class DoclingLayoutDetector(LayoutDetector):
    """Docling（MIT）后端；仅在选择 docling 时导入并下载模型。"""

    name = "docling"

    def __init__(self):
        self._converter = None
        self._doc = None
        self._path = None
        self._reason = ""

    def available(self):
        try:
            import docling  # noqa: F401
        except Exception as e:
            self._reason = f"未安装 docling: {e}"
            return False
        return True

    def _load(self, pdf_path):
        if self._doc is not None and self._path == pdf_path:
            return self._doc
        from docling.document_converter import DocumentConverter

        if self._converter is None:
            self._converter = DocumentConverter()
        result = self._converter.convert(pdf_path)
        self._doc = getattr(result, "document", result)
        self._path = pdf_path
        return self._doc

    def detect(self, img_arr, pdf_path=None, page_no=None, dpi=72):
        if not pdf_path or not page_no:
            return []
        try:
            doc = self._load(pdf_path)
            page = getattr(doc, "pages", {}).get(page_no)
            page_h = None
            size = getattr(page, "size", None) if page is not None else None
            if size is not None:
                height = getattr(size, "height", None)
                if height is None and isinstance(size, dict):
                    height = size.get("height")
                if height is not None:
                    page_h = float(height)
            scale = float(dpi) / 72.0
            out = []
            for item, _level in doc.iterate_items():
                label = str(getattr(item, "label", "")).lower()
                label = label.split(".")[-1]
                for prov in getattr(item, "prov", []) or []:
                    if getattr(prov, "page_no", None) != page_no:
                        continue
                    bbox = getattr(prov, "bbox", None)
                    if bbox is None:
                        continue
                    if page_h and hasattr(bbox, "to_top_left_origin"):
                        bbox = bbox.to_top_left_origin(page_height=page_h)
                    try:
                        x0 = float(bbox.l) * scale
                        y0 = float(bbox.t) * scale
                        x1 = float(bbox.r) * scale
                        y1 = float(bbox.b) * scale
                    except (AttributeError, TypeError, ValueError):
                        continue
                    if x1 < x0:
                        x0, x1 = x1, x0
                    if y1 < y0:
                        y0, y1 = y1, y0
                    out.append(LayoutBox(label, x0, y0, x1, y1))
            return out
        except Exception as e:
            print(f"[layout] docling 失败，回退阶段1: {e}", file=sys.stderr)
            return []


class PaddleLayoutDetector(LayoutDetector):
    """PaddleOCR PP-Structure（Apache-2.0）后端，尽力兼容 2.x/3.x。"""

    name = "paddle"

    def __init__(self):
        self._engine = None
        self._mode = ""

    def available(self):
        try:
            import paddleocr  # noqa: F401
        except Exception:
            return False
        return True

    def _ensure(self):
        if self._engine is not None:
            return
        try:
            from paddleocr import PPStructureV3

            self._engine = PPStructureV3()
            self._mode = "v3"
            return
        except Exception:
            pass
        try:
            from paddleocr import PPStructure

            self._engine = PPStructure(show_log=False)
            self._mode = "v2"
            return
        except Exception as e:
            raise LayoutUnavailable(f"未找到 PPStructure: {e}")

    def detect(self, img_arr, pdf_path=None, page_no=None, dpi=72):
        try:
            self._ensure()
        except LayoutUnavailable as e:
            print(f"[layout] paddle 不可用，回退阶段1: {e}", file=sys.stderr)
            return []
        try:
            image = img_arr[:, :, ::-1].copy()
            if self._mode == "v2":
                result = self._engine(image)
            else:
                try:
                    result = self._engine.predict(input=image)
                except TypeError:
                    result = self._engine.predict(image)
        except Exception as e:
            print(f"[layout] paddle 失败，回退阶段1: {e}", file=sys.stderr)
            return []
        return self._parse(result)

    def _parse(self, result):
        items = []

        def walk(value):
            if isinstance(value, dict):
                label = value.get("type") or value.get("label")
                box = value.get("bbox") or value.get("box")
                if label and box and len(box) >= 4:
                    try:
                        items.append((str(label), [float(v) for v in box[:4]]))
                    except (TypeError, ValueError):
                        pass
                for key in ("layout_det_res", "parsing_res_list", "res"):
                    if key in value:
                        walk(value[key])
                return
            if isinstance(value, (list, tuple)):
                for item in value:
                    walk(item)
                return
            for key in ("json", "to_dict"):
                attr = getattr(value, key, None)
                if attr is None:
                    continue
                try:
                    data = attr() if callable(attr) else attr
                except Exception:
                    continue
                walk(data)
                return

        walk(result)
        out = []
        for label, box in items:
            x0, y0, x1, y1 = box
            if x1 < x0:
                x0, x1 = x1, x0
            if y1 < y0:
                y0, y1 = y1, y0
            out.append(LayoutBox(label, x0, y0, x1, y1))
        return out


_BACKENDS = {
    "pdf": PdfLayoutDetector,
    "docling": DoclingLayoutDetector,
    "paddle": PaddleLayoutDetector,
}


def build_layout_detector(name):
    """按名称构建后端；none/未安装/配置错误时返回 None（回退阶段1）。"""
    key = str(name or "none").strip().lower()
    if key in ("", "none", "off", "0", "false"):
        return None
    cls = _BACKENDS.get(key)
    if cls is None:
        print(f"[layout] 未知 layout_detector={name!r}，回退阶段1",
              file=sys.stderr)
        return None
    try:
        detector = cls()
    except Exception as e:
        print(f"[layout] {key} 初始化失败，回退阶段1: {e}", file=sys.stderr)
        return None
    if not detector.available():
        reason = getattr(detector, "_reason", "") or "依赖不可用"
        print(f"[layout] {key} 不可用，回退阶段1: {reason}", file=sys.stderr)
        return None
    return detector
