"""Profile 加载/合并与术语表测试。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from glossary.loader import Glossary, TextProtector  # noqa: E402
from profiles.loader import load_profile  # noqa: E402


def test_load_builtin_profiles():
    general = load_profile("general")
    assert general.source_languages == ["auto"]
    assert general.target_language == "zh"
    assert general.filter_mode == "general"
    comic = load_profile("comic")
    assert comic.source_languages == ["ja"]
    assert comic.filter_mode == "comic"
    # JSON 字符串键应转成 int，兼容旧过滤代码
    assert 12 in comic.filter_options["ART_REGIONS_MANUAL"]


def test_profile_filter_overlay():
    profile = load_profile("comic")
    view = profile.filter_config(config)
    assert view.OCR_CONFIDENCE_THRESHOLD == 0.55
    assert 3 in view.WATERMARK_BAND_PAGES


def test_profile_override(tmp_path):
    override = tmp_path / "override.json"
    override.write_text(
        '{"name": "custom", "filter_options": {"header_ratio": 0.2}}',
        encoding="utf-8",
    )
    profile = load_profile("general", str(override))
    assert profile.name == "custom"
    assert profile.option("header_ratio") == 0.2
    # 未覆盖的字段保留默认
    assert profile.option("footer_ratio") == 0.07


def test_glossary_protect_restore():
    glossary = Glossary([
        {"source": "CPU", "target": "中央处理器"},
        {"source": "Transformer", "target": "变换器"},
    ])
    protector = TextProtector(
        glossary,
        [r"https?://[^\s]+", r"[\w.+-]+@[\w-]+\.[\w.-]+"],
    )
    text = "CPU and Transformer: https://example.com a@b.com"
    protected, mapping = protector.prepare(text)
    assert "CPU" not in protected
    assert "https://example.com" not in protected
    restored = protector.restore(protected, mapping)
    # 术语替换为目标译法，受保护的正则片段原样还原
    assert "中央处理器" in restored
    assert "变换器" in restored
    assert "https://example.com" in restored
    assert "a@b.com" in restored


def test_glossary_short_term_does_not_corrupt_placeholder():
    glossary = Glossary([
        {"source": "Transformer", "target": "变换器"},
        {"source": "T", "target": "T译"},
    ])
    protected, mapping = glossary.protect("Transformer T")
    # 两个术语都应命中，且占位符没有被短词二次替换
    assert protected == "⟦T0⟧ ⟦T1⟧"
    assert mapping == {"⟦T0⟧": "变换器", "⟦T1⟧": "T译"}


def test_default_protector_covers_url_email_code():
    protector = TextProtector()
    text = "see https://example.com a@b.com `x = 1` foo(bar)"
    protected, mapping = protector.prepare(text)
    for raw in ("https://example.com", "a@b.com", "`x = 1`", "foo(bar)"):
        assert raw not in protected
    assert protector.restore(protected, mapping) == text


def test_restore_reappends_dropped_placeholder():
    restored = TextProtector.restore(
        "详细信息请访问：", {"⟦P0_0⟧": "https://example.com"}
    )
    assert restored.startswith("详细信息请访问：")
    assert "https://example.com" in restored


def test_glossary_prompt_only_matched():
    glossary = Glossary([
        {"source": "CPU", "target": "中央处理器"},
        {"source": "GPU", "target": "图形处理器"},
    ])
    block = glossary.prompt_block(["CPU 使用说明"])
    assert "CPU => 中央处理器" in block
    assert "GPU" not in block
