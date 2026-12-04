"""提取路由：按 Profile/CLI 模式逐页选择数字文字层或 OCR。"""

from extract.base import PageContent
from extract.digital import DigitalExtractor
from extract.image_text import ImageTextExtractor
from extract.ocr import OCRExtractor


class ExtractionRouter:
    """mode: auto / digital / ocr / hybrid。

    auto: 数字文字层字符足够则用 digital；图片正文远多于文字层时用
          hybrid（图片区 OCR + 图片外数字文字）；否则整页 OCR。
    digital: 强制数字文字层，失败报错。
    ocr: 强制整页 OCR。
    hybrid: 数字文字层 + 页面内大图 OCR，两种结果合并去重。
    """

    def __init__(self, profile=None, ocr=None, mode=None,
                 output_mode="image"):
        self.profile = profile
        self.mode = mode or getattr(profile, "extraction", "auto") or "auto"
        self.min_digital_chars = int(
            profile.option("min_digital_chars", 30) if profile else 30
        )
        # 有内嵌大图时，文字层字符少于此值则补做图片 OCR
        self.hybrid_min_digital_chars = int(
            profile.option("hybrid_min_digital_chars", 300)
            if profile else 300
        )
        self.min_image_pixels = int(
            profile.option("min_image_pixels", 120000) if profile else 120000
        )
        self.digital = DigitalExtractor()
        self.ocr = OCRExtractor(ocr)
        self.image_text = ImageTextExtractor(
            self.ocr, min_image_pixels=self.min_image_pixels
        )
        # 可选中文本模式无法写入 OCR 结果，禁用 hybrid
        self.allow_hybrid = output_mode != "text"

    def extract(self, pdf_path, page_no, dpi, png_path=None, image=None):
        mode = self.mode
        digital = []
        chars = 0
        if self.digital.available():
            digital = self.digital.extract(pdf_path, page_no, dpi)
            chars = sum(len(r.text or "") for r in digital)
        elif mode == "digital":
            raise RuntimeError("digital 模式需要安装 pymupdf")

        if mode == "digital":
            if chars > 0:
                return PageContent(
                    page_no, "digital", digital, image=image,
                    png_path=png_path, text_chars=chars,
                )
            raise RuntimeError(
                f"第 {page_no} 页没有可用文字层，无法使用 digital 模式"
            )

        if mode == "ocr":
            return self._full_ocr(page_no, png_path, dpi, image)

        boxes = []
        if self.image_text is not None and self.allow_hybrid:
            boxes = self.image_text.image_boxes(pdf_path, page_no, dpi)

        use_hybrid = (
            self.allow_hybrid
            and boxes
            and (
                mode == "hybrid"
                or (
                    mode == "auto"
                    and chars < self.hybrid_min_digital_chars
                )
            )
        )
        if use_hybrid:
            regions = self._hybrid(
                pdf_path, page_no, dpi, digital, boxes
            )
            if regions:
                total = sum(len(r.text or "") for r in regions)
                return PageContent(
                    page_no, "hybrid", regions, image=image,
                    png_path=png_path, text_chars=total,
                )

        if chars >= self.min_digital_chars:
            return PageContent(
                page_no, "digital", digital, image=image,
                png_path=png_path, text_chars=chars,
            )

        return self._full_ocr(page_no, png_path, dpi, image)

    def art_boxes(self, pdf_path, page_no, dpi):
        """返回页面内嵌图片框，供插画/图表保护使用。"""
        if self.image_text is None:
            return []
        try:
            return self.image_text.image_boxes(
                pdf_path, page_no, dpi, min_pixels=1
            )
        except Exception:
            return []

    def _hybrid(self, pdf_path, page_no, dpi, digital, boxes):
        """图片 OCR 结果 + 图片外的数字文字；图片内数字文字由 OCR 取代。"""
        image_regions, _ = self.image_text.extract(
            pdf_path, page_no, dpi
        )
        if not image_regions:
            return []
        outside = [
            r for r in digital if not _inside_boxes(r, boxes)
        ]
        return outside + image_regions

    def _full_ocr(self, page_no, png_path, dpi, image):
        regions = self.ocr.extract(png_path, dpi)
        chars = sum(len(r.text or "") for r in regions)
        return PageContent(
            page_no, "ocr", regions, image=image,
            png_path=png_path, text_chars=chars,
        )

    def close(self):
        self.digital.close()
        if self.image_text is not None:
            self.image_text.close()


def _inside_boxes(region, boxes):
    """区域中心点是否落在任一图片框内。"""
    cx = (region.x_min + region.x_max) / 2
    cy = (region.y_min + region.y_max) / 2
    for x0, y0, x1, y1 in boxes:
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            return True
    return False
