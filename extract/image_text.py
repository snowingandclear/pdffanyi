"""对 PDF 页面内嵌的大图做 OCR，并把坐标映射回页面像素空间。

很多电子书/扫描件是"图片正文 + 零星隐藏文字层"的混合型 PDF：
可见正文其实在整块图片里，文字层只有页眉页脚等少量字符。
这种情况仅读文字层会漏翻大部分正文，需要把大图单独 OCR 后与
图片外的数字文字合并。
"""

import io
import os
import tempfile

from PIL import Image

from pdf_translate.ocr_engine import OCRRegion


class ImageTextExtractor:
    """识别页面内嵌大图中的文字。"""

    def __init__(self, ocr, min_image_pixels=120000, upscale_below=1000,
                 min_avg_chars=2.5):
        """初始化图片文字识别器

        Args:
            ocr: OCR 引擎，需提供 recognize(image_path, dpi) 方法
            min_image_pixels: 参与 OCR 的图片最小原始像素数
            upscale_below: 最短边小于该值的图片放大后再 OCR
            min_avg_chars: 平均每框字符数低于该值视为噪声，整图结果丢弃
        """
        self.ocr = ocr
        self.min_image_pixels = int(min_image_pixels)
        self.upscale_below = int(upscale_below)
        self.min_avg_chars = float(min_avg_chars)
        self._doc = None
        self._path = None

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

    def image_boxes(self, pdf_path, page_no, dpi, min_pixels=None):
        """返回页面中的大图框（页面像素坐标）。

        默认按 min_image_pixels 过滤；layout/插画保护场景可传
        min_pixels=1 获取全部内嵌图片框。
        """
        scale = float(dpi) / 72.0
        if min_pixels is None:
            min_pixels = self.min_image_pixels
        min_pixels = int(min_pixels)
        try:
            doc = self._open(pdf_path)
            page = doc[page_no - 1]
        except Exception:
            return []
        boxes = []
        seen = set()
        try:
            images = page.get_images(full=True)
        except Exception:
            return []
        for item in images:
            xref, width, height = item[0], item[2], item[3]
            if xref in seen or width * height < min_pixels:
                continue
            seen.add(xref)
            try:
                rects = page.get_image_rects(xref)
            except Exception:
                continue
            for rect in rects:
                if rect.width <= 1 or rect.height <= 1:
                    continue
                boxes.append((
                    rect.x0 * scale,
                    rect.y0 * scale,
                    rect.x1 * scale,
                    rect.y1 * scale,
                ))
        return boxes

    def extract(self, pdf_path, page_no, dpi):
        """识别页面内所有大图，返回 (regions, boxes)。

        regions 的坐标已映射到页面像素空间，boxes 为对应的图片框。
        """
        scale = float(dpi) / 72.0
        try:
            doc = self._open(pdf_path)
            page = doc[page_no - 1]
        except Exception:
            return [], []
        boxes = []
        regions = []
        seen = set()
        try:
            images = page.get_images(full=True)
        except Exception:
            return [], []
        for item in images:
            xref, width, height = item[0], item[2], item[3]
            if xref in seen or width * height < self.min_image_pixels:
                continue
            seen.add(xref)
            try:
                rects = page.get_image_rects(xref)
            except Exception:
                continue
            rects = [
                r for r in rects if r.width > 1 and r.height > 1
            ]
            if not rects:
                continue
            page_boxes = [
                (
                    r.x0 * scale,
                    r.y0 * scale,
                    r.x1 * scale,
                    r.y1 * scale,
                )
                for r in rects
            ]
            boxes.extend(page_boxes)
            try:
                info = doc.extract_image(xref)
                raw = info.get("image")
                image = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception:
                continue
            scale_up = 3 if max(image.size) < self.upscale_below else 1
            if scale_up > 1:
                image = image.resize(
                    (image.width * scale_up, image.height * scale_up),
                    Image.LANCZOS,
                )
            proc_w, proc_h = image.size
            with tempfile.NamedTemporaryFile(
                suffix=".png", delete=False
            ) as f:
                image_path = f.name
            try:
                image.save(image_path)
                recognized = self.ocr.recognize(
                    image_path, dpi=dpi * scale_up
                )
            except Exception:
                recognized = []
            finally:
                try:
                    os.remove(image_path)
                except OSError:
                    pass
            recognized = self._filter_regions(recognized)
            for rect, page_box in zip(rects, page_boxes):
                for region in recognized:
                    regions.append(
                        _map_region(
                            region, proc_w, proc_h, rect, scale
                        )
                    )
        return regions, boxes

    def _filter_regions(self, regions):
        """过滤图片 OCR 的明显噪声。"""
        regions = [
            r for r in regions
            if (r.text or "").strip()
            and getattr(r, "score", 0) >= 30
        ]
        if not regions:
            return []
        avg = sum(len(r.text.strip()) for r in regions) / len(regions)
        if len(regions) >= 4 and avg < self.min_avg_chars:
            return []
        return regions

    def close(self):
        if self._doc is not None:
            try:
                self._doc.close()
            except Exception:
                pass
        self._doc = None
        self._path = None


def _map_region(region, proc_w, proc_h, rect, scale):
    """把图片内 OCR 坐标映射到页面像素坐标。"""
    x0 = rect.x0 * scale
    y0 = rect.y0 * scale
    sx = (rect.width * scale) / max(proc_w, 1)
    sy = (rect.height * scale) / max(proc_h, 1)
    poly = [
        [x0 + float(p[0]) * sx, y0 + float(p[1]) * sy]
        for p in region.poly.tolist()
    ]
    words = []
    for text, box, conf in region.words:
        left, top, width, height = box
        words.append((
            text,
            (x0 + left * sx, y0 + top * sy, width * sx, height * sy),
            conf,
        ))
    mapped = OCRRegion(region.text, poly, region.score, words=words)
    mapped.min_word_conf = getattr(region, "min_word_conf", region.score)
    mapped.source = "image_ocr"
    return mapped
