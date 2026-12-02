"""提取层统一数据结构。

数字 PDF 与扫描件最终都产出 OCRRegion 列表，复用现有过滤/分行/渲染管线；
PageContent 额外记录本页实际使用的提取方式。
"""


class PageContent:
    """单页提取结果。"""

    def __init__(self, page_no, source, regions, image=None,
                 png_path=None, text_chars=0, meta=None):
        self.page_no = page_no
        self.source = source          # "digital" | "ocr"
        self.regions = regions        # OCRRegion 列表（数字路径也适配为此结构）
        self.image = image            # PIL Image，可选
        self.png_path = png_path
        self.text_chars = text_chars
        self.meta = meta or {}

    def __repr__(self):
        return (
            f"PageContent(page={self.page_no}, source={self.source!r}, "
            f"regions={len(self.regions)}, chars={self.text_chars})"
        )
