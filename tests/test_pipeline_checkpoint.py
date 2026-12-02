"""断点指纹测试：Profile/术语表变化应使旧断点失效。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from glossary.loader import Glossary  # noqa: E402
from pdf_translate.pipeline import Pipeline  # noqa: E402
from profiles.loader import Profile, load_profile  # noqa: E402


def make_pipeline(glossary=None, profile=None):
    return Pipeline(config, profile=profile or "general", glossary=glossary)


def test_checkpoint_meta_tracks_glossary_and_profile():
    p1 = make_pipeline()
    meta1 = p1._checkpoint_meta()
    assert meta1["profile"] == "general"
    assert meta1["glossary_hash"] == ""
    assert meta1["profile_hash"]

    g = Glossary([{"source": "CPU", "target": "中央处理器"}])
    meta2 = make_pipeline(glossary=g)._checkpoint_meta()
    assert meta2["glossary"] == 1
    assert meta2["glossary_hash"]

    data = load_profile("general").to_dict()
    data["filter_options"] = {"header_ratio": 0.2}
    meta3 = make_pipeline(profile=Profile(data))._checkpoint_meta()
    assert meta3["profile_hash"] != meta1["profile_hash"]
