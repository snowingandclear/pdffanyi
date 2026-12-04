"""Profile 加载：行业/文档类型配置，驱动过滤、提取、提示词与渲染。

内置配置为 JSON（无第三方依赖）；若安装了 PyYAML，也支持 .yaml/.yml。
单个文档的页级覆盖可通过 override 文件深度合并。
"""

import copy
import json
import os

PROFILE_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULTS = {
    "name": "general",
    "source_languages": ["auto"],
    "target_language": "zh",
    "extraction": "auto",
    "filter_mode": "general",
    "filters": ["confidence", "boilerplate"],
    "translate_tables": True,
    "translate_headers_footers": False,
    "translate_watermarks": False,
    "translate_ui": True,
    "translate_illustrations": True,
    "layout_detector": "none",
    "prompt_role": "你是专业翻译，忠实、准确，保留数字、单位、专有名词与原有结构。",
    "prompt_extra": "不要解释、不要总结、不要添加原文没有的内容。",
    "glossary": None,
    "protect_patterns": [
        r"https?://[^\s)）]+",
        r"[\w.+-]+@[\w-]+\.[\w.-]+",
    ],
    "font_candidates": [],
    "min_font_size": 8,
    "max_font_size": 96,
    "manual_regions": {},
    "skip_regions": {},
    "toc_force_regions": {},
    "watermark_bands": {},
    "filter_options": {},
}


def _int_keyed(value):
    """把 {"12": [...]} 转成 {12: [...]}，兼容 JSON 的字符串键。"""
    if not isinstance(value, dict):
        return value
    out = {}
    for key, item in value.items():
        try:
            key = int(key)
        except (TypeError, ValueError):
            pass
        out[key] = item
    return out


def _normalize_regions(merged):
    for key in (
        "manual_regions", "skip_regions", "toc_force_regions", "watermark_bands"
    ):
        if key in merged:
            merged[key] = _int_keyed(merged[key])
    options = merged.get("filter_options") or {}
    for key, value in list(options.items()):
        if key.endswith("_MANUAL") or key.endswith("_BAND_PAGES"):
            options[key] = _int_keyed(value)
    return merged


class Profile:
    """一个行业/文档类型的配置对象。"""

    def __init__(self, data, path=None):
        merged = copy.deepcopy(DEFAULTS)
        merged.update(copy.deepcopy(data or {}))
        _normalize_regions(merged)
        self.path = path
        self.name = merged["name"]
        self.source_languages = merged["source_languages"]
        self.target_language = merged["target_language"]
        self.extraction = merged["extraction"]
        self.filter_mode = merged["filter_mode"]
        self.filters = merged["filters"]
        self.translate_tables = merged["translate_tables"]
        self.translate_headers_footers = merged["translate_headers_footers"]
        self.translate_watermarks = merged["translate_watermarks"]
        self.translate_ui = merged["translate_ui"]
        self.translate_illustrations = merged["translate_illustrations"]
        self.layout_detector = merged["layout_detector"]
        self.prompt_role = merged["prompt_role"]
        self.prompt_extra = merged["prompt_extra"]
        self.glossary = merged["glossary"]
        self.protect_patterns = merged["protect_patterns"]
        self.font_candidates = merged["font_candidates"]
        self.min_font_size = merged["min_font_size"]
        self.max_font_size = merged["max_font_size"]
        self.manual_regions = merged["manual_regions"]
        self.skip_regions = merged["skip_regions"]
        self.toc_force_regions = merged["toc_force_regions"]
        self.watermark_bands = merged["watermark_bands"]
        self.filter_options = merged["filter_options"]
        self._raw = merged

    def get(self, key, default=None):
        return self._raw.get(key, default)

    def option(self, key, default=None):
        return self.filter_options.get(key, default)

    def default_source(self, fallback="auto"):
        source = self.source_languages[0] if self.source_languages else fallback
        return source or fallback

    def filter_config(self, config):
        """返回 config 的覆盖视图：Profile.filter_options 优先。"""
        return ConfigOverlay(config, self.filter_options)

    def to_dict(self):
        return copy.deepcopy(self._raw)


class ConfigOverlay:
    """把 Profile.filter_options 叠加到 config 上，供旧过滤代码读取。"""

    def __init__(self, config, options):
        object.__setattr__(self, "_config", config)
        object.__setattr__(self, "_options", options or {})

    def __getattr__(self, name):
        options = object.__getattribute__(self, "_options")
        if name in options:
            return options[name]
        config = object.__getattribute__(self, "_config")
        return getattr(config, name)


def _read_file(path):
    ext = os.path.splitext(path)[1].lower()
    with open(path, encoding="utf-8") as f:
        if ext in (".yaml", ".yml"):
            try:
                import yaml
            except ImportError as e:
                raise RuntimeError(
                    "读取 YAML profile 需要 pyyaml: pip install pyyaml"
                ) from e
            return yaml.safe_load(f) or {}
        return json.load(f)


def _deep_merge(base, override):
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if (
            isinstance(value, dict)
            and isinstance(result.get(key), dict)
        ):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _resolve_path(name_or_path):
    if not name_or_path:
        return os.path.join(PROFILE_DIR, "general.json")
    if os.path.exists(name_or_path):
        return name_or_path
    for ext in (".json", ".yaml", ".yml"):
        candidate = os.path.join(PROFILE_DIR, name_or_path + ext)
        if os.path.exists(candidate):
            return candidate
    raise FileNotFoundError(f"profile not found: {name_or_path}")


def load_profile(name_or_path=None, override_path=None):
    """加载内置/自定义 Profile，并按需合并 override。"""
    path = _resolve_path(name_or_path)
    data = _read_file(path)
    if not data.get("name"):
        data["name"] = os.path.splitext(os.path.basename(path))[0]
    if override_path:
        data = _deep_merge(data, _read_file(_resolve_path(override_path)))
    return Profile(data, path=path)
