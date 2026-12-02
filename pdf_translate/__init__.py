"""pdffanyi 公共 API（惰性导入，避免子模块循环依赖）。"""

import importlib

__all__ = [
    "LanguageRegistry",
    "LanguageSpec",
    "OCRRegion",
    "TesseractOCR",
    "TextLine",
    "group_lines",
    "Translator",
    "FontManager",
    "Renderer",
    "PageDecision",
    "PageFilter",
    "Pipeline",
    "Profile",
    "load_profile",
    "ExtractionRouter",
    "Glossary",
]

_MAP = {
    "LanguageRegistry": "languages.registry",
    "LanguageSpec": "languages.registry",
    "OCRRegion": "pdf_translate.ocr_engine",
    "TesseractOCR": "pdf_translate.ocr_engine",
    "TextLine": "pdf_translate.layout",
    "group_lines": "pdf_translate.layout",
    "Translator": "pdf_translate.translator",
    "FontManager": "pdf_translate.renderer",
    "Renderer": "pdf_translate.renderer",
    "PageDecision": "pdf_translate.page_filter",
    "PageFilter": "pdf_translate.page_filter",
    "Pipeline": "pdf_translate.pipeline",
    "Profile": "profiles.loader",
    "load_profile": "profiles.loader",
    "ExtractionRouter": "extract.router",
    "Glossary": "glossary.loader",
}


def __getattr__(name):
    module = _MAP.get(name)
    if module is None:
        raise AttributeError(f"module 'pdf_translate' has no attribute {name!r}")
    return getattr(importlib.import_module(module), name)
