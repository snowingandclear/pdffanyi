"""通用 Profile 的页面过滤测试（不依赖真实图片）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from pdf_translate.page_filter import PageFilter  # noqa: E402
from profiles.loader import load_profile  # noqa: E402


class FakeRegion:
    def __init__(self, text, x0, y0, x1, y1):
        self.text = text
        self.x_min, self.y_min = x0, y0
        self.x_max, self.y_max = x1, y1
        self.width = x1 - x0
        self.height = y1 - y0
        self.score = 100.0
        self.center_y = (y0 + y1) // 2
        self.regions = []
        self.words = []

    def is_vertical(self):
        return self.height > self.width * 1.5

    def bg_unique_colors(self, img, pad=8):
        return 0


class FakeImage:
    shape = (1200, 1000, 3)


def make_filter(profile_name):
    profile = load_profile(profile_name)
    return PageFilter(profile.filter_config(config), profile=profile)


def test_general_keeps_body_and_drops_boilerplate():
    pf = make_filter("general")
    regions = [
        FakeRegion("正文第一段内容", 100, 300, 700, 340),
        FakeRegion("12", 480, 1160, 520, 1180),
        FakeRegion("www.example.com", 100, 50, 400, 80),
    ]
    decision = pf.apply(FakeImage(), regions, page_no=1)
    assert [r.text for r in decision.kept] == ["正文第一段内容"]


def test_general_is_not_comic_mode():
    assert make_filter("general").general is True
    assert make_filter("comic").general is False


def test_general_skip_regions_protect_tables():
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["skip_regions"] = {"1": [[0, 0, 1000, 600]]}
    profile = Profile(data)
    pf = PageFilter(profile.filter_config(config), profile=profile)
    regions = [
        FakeRegion("表格内容", 100, 100, 700, 200),
        FakeRegion("正文内容", 100, 700, 700, 760),
    ]
    decision = pf.apply(FakeImage(), regions, page_no=1)
    assert [r.text for r in decision.kept] == ["正文内容"]


def test_translate_illustrations_option():
    import numpy as np
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["filter_options"]["ART_REGIONS_MANUAL"] = {1: [[0, 0, 1000, 500]]}
    profile = Profile(data)
    img = np.zeros((1200, 1000, 3), dtype=np.uint8)
    regions = [
        FakeRegion("插图文字", 100, 300, 600, 340),
        FakeRegion("正文内容", 100, 700, 700, 760),
    ]

    pf = PageFilter(
        profile.filter_config(config), profile=profile,
        translate_illustrations=True,
    )
    decision = pf.apply(img, regions, page_no=1)
    assert [r.text for r in decision.kept] == ["插图文字", "正文内容"]

    skip = PageFilter(
        profile.filter_config(config), profile=profile,
        translate_illustrations=False,
    )
    decision = skip.apply(img, regions, page_no=1)
    assert [r.text for r in decision.kept] == ["正文内容"]


def test_general_keeps_hyphen_continuation():
    import numpy as np

    pf = make_filter("general")
    pf.translate_illustrations = False
    img = np.zeros((1200, 1000, 3), dtype=np.uint8)
    regions = [
        FakeRegion("practice it step-", 100, 300, 800, 340),
        FakeRegion("by-step.", 100, 345, 300, 385),
    ]
    decision = pf.apply(img, regions, page_no=1)
    assert [r.text for r in decision.kept] == [
        "practice it step-", "by-step."
    ]


def test_group_lines_merges_hyphen_continuation():
    from pdf_translate.layout import group_lines

    lines = group_lines([
        FakeRegion("practice it step-", 100, 300, 800, 340),
        FakeRegion("by-step.", 100, 345, 300, 385),
    ])
    assert len(lines) == 1
    assert lines[0].text == "practice it step-by-step."


def test_profile_illustration_defaults():
    assert load_profile("general").translate_illustrations is True
    assert load_profile("comic").translate_illustrations is False


def test_skip_illustrations_drops_wide_bright_art_text():
    import numpy as np
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["filter_options"]["ART_REGIONS_MANUAL"] = {1: [[0, 0, 1000, 500]]}
    profile = Profile(data)
    img = np.full((1200, 1000, 3), 255, dtype=np.uint8)
    pf = PageFilter(
        profile.filter_config(config), profile=profile,
        translate_illustrations=False,
    )
    regions = [FakeRegion("大きな挿絵文字", 100, 200, 900, 300)]
    decision = pf.apply(img, regions, page_no=1)
    assert decision.kept == []


def test_skip_illustrations_prefilters_art_before_line_merge():
    import numpy as np
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["filter_options"]["ART_REGIONS_MANUAL"] = {1: [[0, 0, 520, 500]]}
    profile = Profile(data)
    img = np.full((1200, 1000, 3), 255, dtype=np.uint8)
    pf = PageFilter(
        profile.filter_config(config), profile=profile,
        translate_illustrations=False,
    )
    regions = [
        FakeRegion("挿絵の文字", 100, 300, 520, 340),
        FakeRegion("正文内容です", 540, 300, 900, 340),
    ]
    decision = pf.apply(img, regions, page_no=1)
    assert [r.text for r in decision.kept] == ["正文内容です"]


def test_pdf_image_boxes_are_used_as_art_regions():
    import numpy as np
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["filter_options"]["ART_REGIONS_MANUAL"] = {}
    profile = Profile(data)
    img = np.full((1200, 1000, 3), 255, dtype=np.uint8)
    pf = PageFilter(
        profile.filter_config(config), profile=profile,
        translate_illustrations=False,
    )
    regions = [
        FakeRegion("图表文字", 100, 100, 600, 140),
        FakeRegion("正文内容", 100, 700, 700, 740),
    ]
    decision = pf.apply(
        img, regions, page_no=1,
        art_regions=[(0, 0, 1000, 500)],
    )
    assert [r.text for r in decision.kept] == ["正文内容"]


def test_full_page_pdf_image_box_is_ignored():
    import numpy as np
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["filter_options"]["ART_REGIONS_MANUAL"] = {}
    profile = Profile(data)
    img = np.full((1200, 1000, 3), 255, dtype=np.uint8)
    pf = PageFilter(
        profile.filter_config(config), profile=profile,
        translate_illustrations=False,
    )
    regions = [FakeRegion("正文内容", 100, 700, 700, 740)]
    decision = pf.apply(
        img, regions, page_no=1,
        art_regions=[(0, 0, 1000, 1200)],
    )
    assert [r.text for r in decision.kept] == ["正文内容"]


def test_group_lines_group_key_prevents_cross_region_merge():
    from pdf_translate.layout import group_lines

    regions = [
        FakeRegion("插图文字", 100, 300, 520, 340),
        FakeRegion("正文内容", 540, 300, 900, 340),
    ]
    lines = group_lines(
        regions, group_key=lambda r: r.text.startswith("正文")
    )
    assert len(lines) == 2


def test_optional_gray_lineart_detection():
    import numpy as np
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["filter_options"]["ART_REGIONS_MANUAL"] = {}
    data["filter_options"]["ART_GRAY_ENABLED"] = True
    profile = Profile(data)
    img = np.full((1200, 1000, 3), 255, dtype=np.uint8)
    img[200:900, 150:850] = (80, 80, 80)
    pf = PageFilter(
        profile.filter_config(config), profile=profile,
        translate_illustrations=False,
    )
    regions = [
        FakeRegion("线稿内文字", 300, 300, 700, 340),
        FakeRegion("正文内容", 100, 1000, 700, 1040),
    ]
    decision = pf.apply(img, regions, page_no=1)
    assert [r.text for r in decision.kept] == ["正文内容"]


def test_layout_protected_regions_are_not_translated():
    import numpy as np
    from profiles.loader import Profile

    data = load_profile("general").to_dict()
    data["filter_options"]["ART_REGIONS_MANUAL"] = {}
    profile = Profile(data)
    img = np.full((1200, 1000, 3), 255, dtype=np.uint8)
    pf = PageFilter(profile.filter_config(config), profile=profile)
    regions = [
        FakeRegion("図表の文字", 100, 100, 600, 140),
        FakeRegion("本文内容", 100, 700, 700, 740),
    ]
    decision = pf.apply(
        img, regions, page_no=1,
        protected_regions=[(0, 0, 800, 400)],
    )
    assert [r.text for r in decision.kept] == ["本文内容"]
    assert decision.protected_regions == [(0, 0, 800, 400)]
