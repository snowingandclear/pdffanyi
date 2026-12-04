"""阶段2 版面检测抽象/回退与 Pipeline 接线测试。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

import config  # noqa: E402
import detect.layout as layout_mod  # noqa: E402
from detect.layout import LayoutBox, build_layout_detector  # noqa: E402
from pdf_translate.pipeline import Pipeline  # noqa: E402
from profiles.loader import Profile, load_profile  # noqa: E402


class _Unavailable(layout_mod.LayoutDetector):
    def available(self):
        return False


class _Boom(layout_mod.LayoutDetector):
    def available(self):
        return True

    def detect(self, img_arr, pdf_path=None, page_no=None, dpi=72):
        raise RuntimeError("boom")


class _Fake(layout_mod.LayoutDetector):
    def detect(self, img_arr, pdf_path=None, page_no=None, dpi=72):
        return [
            LayoutBox("figure", 10, 20, 110, 220),
            LayoutBox("text", 20, 300, 200, 320),
        ]


def test_layout_box_protected_labels():
    assert LayoutBox("figure", 0, 0, 1, 1).protected
    assert LayoutBox("table", 0, 0, 1, 1).protected
    assert LayoutBox("caption", 0, 0, 1, 1).protected
    assert not LayoutBox("text", 0, 0, 1, 1).protected


def test_build_layout_detector_none_and_unknown():
    assert build_layout_detector("none") is None
    assert build_layout_detector("") is None
    assert build_layout_detector("not-a-backend") is None


def test_build_layout_detector_unavailable_falls_back(monkeypatch):
    monkeypatch.setitem(layout_mod._BACKENDS, "fakebad", _Unavailable)
    assert build_layout_detector("fakebad") is None


def test_detect_layout_boxes_catches_backend_exception():
    profile = Profile(load_profile("general").to_dict())
    pipeline = Pipeline(config, profile=profile, layout_detector=_Boom())
    assert pipeline._detect_layout_boxes(
        np.zeros((100, 100, 3), dtype=np.uint8), "x.pdf", 1, 72
    ) == []


def test_pipeline_reads_layout_detector_from_profile():
    data = load_profile("general").to_dict()
    data["layout_detector"] = "pdf"
    pipeline = Pipeline(config, profile=Profile(data))
    assert pipeline.layout_detector is not None
    assert pipeline.layout_detector.name == "pdf"
    pipeline.layout_detector.close()


def test_pipeline_explicit_none_disables_profile_detector():
    data = load_profile("general").to_dict()
    data["layout_detector"] = "pdf"
    pipeline = Pipeline(
        config, profile=Profile(data), layout_detector="none"
    )
    assert pipeline.layout_detector is None


def test_fake_detector_returns_protected_boxes():
    detector = _Fake()
    boxes = detector.detect(np.zeros((300, 300, 3), dtype=np.uint8))
    assert [b.label for b in boxes if b.protected] == ["figure"]
