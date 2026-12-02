"""可选的可选中文本 PDF 输出（PyMuPDF redaction + insert_textbox）。

仅对数字文字层页面可用；扫描件仍应使用默认的图片覆盖输出。
"""


def _color01(color):
    if not color:
        return (0, 0, 0)
    r, g, b = color[:3]
    return (r / 255.0, g / 255.0, b / 255.0)


def _insert(page, rect, text, fontname, fontsize, color):
    """尝试写入文本，放不下时逐步缩小字号。"""
    size = max(float(fontsize or 10), 4.0)
    while size >= 4.0:
        try:
            rc = page.insert_textbox(
                rect, text, fontsize=size, fontname=fontname,
                color=color, align=0,
            )
        except Exception:
            rc = -1
        if rc >= 0:
            return True
        size -= 1.0
    return False


def write_text_pdf(input_path, output_path, pages, font_path=None):
    """把译文写入原 PDF 文字层。

    Args:
        input_path: 原始 PDF
        output_path: 输出 PDF
        pages: {page_no(1-based): [{"bbox": (x0,y0,x1,y1)pt, "text": ..., "font_size": pt, "color": (r,g,b)}]}
        font_path: 中文字体文件路径
    """
    import fitz

    doc = fitz.open(input_path)
    fontname = "china-s"
    failed = 0
    try:
        for page_no, items in pages.items():
            page = doc[page_no - 1]
            rects = [fitz.Rect(item["bbox"]) for item in items]
            for rect in rects:
                page.add_redact_annot(rect)
            try:
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
            except Exception:
                page.apply_redactions()
            if font_path:
                try:
                    page.insert_font(fontname="pdffanyi", fontfile=font_path)
                    fontname = "pdffanyi"
                except Exception:
                    fontname = "china-s"
            for item in items:
                text = (item.get("text") or "").strip()
                if not text:
                    continue
                ok = _insert(
                    page,
                    fitz.Rect(item["bbox"]),
                    text,
                    fontname,
                    item.get("font_size") or 10,
                    _color01(item.get("color")),
                )
                if not ok:
                    failed += 1
        doc.save(output_path, garbage=3, deflate=True)
    finally:
        doc.close()
    if failed:
        print(
            f"[text] 警告: {failed} 行译文放不进原文本框，已忽略；"
            "可改用 --output-mode image 或调大 max_font_size",
            flush=True,
        )
