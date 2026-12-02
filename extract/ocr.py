"""扫描件 OCR 提取（Tesseract）。"""

from pdf_translate.ocr_engine import TesseractOCR


class OCRExtractor:
    def __init__(self, ocr=None):
        self.ocr = ocr or TesseractOCR()

    def extract(self, png_path, dpi):
        return self.ocr.recognize(png_path, dpi=dpi)

    def recognize(self, png_path, dpi):
        return self.extract(png_path, dpi)
