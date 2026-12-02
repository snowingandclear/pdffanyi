"""语言注册表与翻译器语言参数测试。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from languages.registry import LanguageRegistry  # noqa: E402


def test_detect_languages():
    r = LanguageRegistry()
    assert r.detect("これは日本語のテストです") == "ja"
    assert r.detect("这是一个中文测试") == "zh"
    assert r.detect("This is an English sentence") == "en"
    assert r.detect("12345 !!!") == ""


def test_detect_mixed_prefers_japanese():
    r = LanguageRegistry()
    assert r.detect("PDF を翻訳する") == "ja"
    assert r.detect("中文 English 混排") == "zh"


def test_resolve_source_auto():
    r = LanguageRegistry()
    assert r.resolve_source("auto", ["hello world"]) == "en"
    assert r.resolve_source("auto", ["日本語です"]) == "ja"
    # 无法检测时回退 auto
    assert r.resolve_source("auto", ["12345"]) == "auto"
    # 指定语言原样返回
    assert r.resolve_source("EN") == "en"


def test_engine_codes():
    r = LanguageRegistry()
    assert r.engine_code("ja", "google") == "ja"
    assert r.engine_code("ja", "youdao") == "ja"
    assert r.engine_code("zh", "google") == "zh-CN"
    assert r.engine_code("zh", "youdao") == "zh-CHS"
    assert r.engine_code("en", "llm") == "英文"
    assert r.engine_code("auto", "google") == "auto"


def test_ocr_pack():
    r = LanguageRegistry()
    assert r.ocr_pack("auto", "zh") == "jpn+chi_sim+eng"
    assert r.ocr_pack("en") == "eng+chi_sim"
    assert r.ocr_pack("ja") == "jpn+eng+chi_sim"
    assert r.ocr_pack("zh") == "chi_sim+eng"


def test_script_regex_matches_source_scripts():
    import re

    r = LanguageRegistry()
    en = re.compile(r.script_regex("en"))
    assert en.search("hello")
    assert not en.search("日本語")
    ja = re.compile(r.script_regex("ja"))
    assert ja.search("日本語")
    auto = re.compile(r.script_regex("auto"))
    assert auto.search("日本語") and auto.search("hello")
