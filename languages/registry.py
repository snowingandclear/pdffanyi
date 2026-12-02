"""语言注册表：集中管理支持的语言及其在各翻译/OCR 引擎中的代码。

首期支持中文(zh)、日文(ja)、英文(en)，目标语言默认简体中文。
新增语言只需在 _LANGUAGES 中登记一条 LanguageSpec，无需改动翻译流程。
"""

import re

# Unicode 脚本范围
KANA_RANGE = "\u3040-\u30ff\u31f0-\u31ff"
HAN_RANGE = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
LATIN_RANGE = "A-Za-z\u00c0-\u024f"
HANGUL_RANGE = "\uac00-\ud7af\u1100-\u11ff"
CYRILLIC_RANGE = "\u0400-\u04ff"
ARABIC_RANGE = "\u0600-\u06ff\u0750-\u077f"
THAI_RANGE = "\u0e00-\u0e7f"

KANA_RE = re.compile(f"[{KANA_RANGE}]")
HAN_RE = re.compile(f"[{HAN_RANGE}]")
LATIN_RE = re.compile(f"[{LATIN_RANGE}]")
HANGUL_RE = re.compile(f"[{HANGUL_RANGE}]")
CYRILLIC_RE = re.compile(f"[{CYRILLIC_RANGE}]")
ARABIC_RE = re.compile(f"[{ARABIC_RANGE}]")
THAI_RE = re.compile(f"[{THAI_RANGE}]")

# 中日英字符（含假名/汉字/拉丁），用于自动源语言的低置信度行判定
CJK_LATIN_RANGE = f"{KANA_RANGE}{HAN_RANGE}{LATIN_RANGE}"


class LanguageSpec:
    """单个语言的元数据与各引擎代码映射。"""

    def __init__(
        self,
        code,
        name,
        script,
        compact,
        vertical,
        ocr_lang,
        google_code,
        youdao_code,
        llm_name,
        script_range,
    ):
        self.code = code                  # 内部代码: zh/ja/en/auto
        self.name = name                  # 显示名
        self.script = script              # 主脚本: han/kana/latin/
        self.compact = compact            # 是否逐字断行（CJK=True）
        self.vertical = vertical          # 是否支持竖排
        self.ocr_lang = ocr_lang          # Tesseract 语言包
        self.google_code = google_code    # Google 翻译代码
        self.youdao_code = youdao_code    # 有道代码；None 表示不支持
        self.llm_name = llm_name          # 提示词中的语言名
        self.script_range = script_range  # 用于低分修复的字符正则范围

    def __repr__(self):
        return f"LanguageSpec({self.code!r}, {self.name!r})"


_LANGUAGES = {
    "auto": LanguageSpec(
        code="auto",
        name="自动检测",
        script="mixed",
        compact=False,
        vertical=False,
        ocr_lang="jpn+chi_sim+eng",
        google_code="auto",
        youdao_code="auto",
        llm_name="原文语言",
        script_range=CJK_LATIN_RANGE,
    ),
    "zh": LanguageSpec(
        code="zh",
        name="简体中文",
        script="han",
        compact=True,
        vertical=True,
        ocr_lang="chi_sim+eng",
        google_code="zh-CN",
        youdao_code="zh-CHS",
        llm_name="简体中文",
        script_range=HAN_RANGE,
    ),
    "ja": LanguageSpec(
        code="ja",
        name="日文",
        script="kana",
        compact=True,
        vertical=True,
        ocr_lang="jpn+eng",
        google_code="ja",
        youdao_code="ja",
        llm_name="日文",
        script_range=f"{KANA_RANGE}{HAN_RANGE}",
    ),
    "en": LanguageSpec(
        code="en",
        name="英文",
        script="latin",
        compact=False,
        vertical=False,
        ocr_lang="eng",
        google_code="en",
        youdao_code="en",
        llm_name="英文",
        script_range=LATIN_RANGE,
    ),
}


class LanguageRegistry:
    """语言查询、检测与引擎代码映射。"""

    def __init__(self, languages=None):
        self._languages = dict(languages or _LANGUAGES)

    def codes(self):
        return [c for c in self._languages if c != "auto"]

    def get(self, code):
        """返回 LanguageSpec；未知代码回退 auto。"""
        if not code:
            return self._languages["auto"]
        code = str(code).strip().lower()
        # 兼容常见外部写法
        aliases = {
            "zh-cn": "zh",
            "zh-chs": "zh",
            "zh_hans": "zh",
            "chi_sim": "zh",
            "japanese": "ja",
            "jpn": "ja",
            "english": "en",
            "eng": "en",
            "auto": "auto",
        }
        code = aliases.get(code, code)
        return self._languages.get(code, self._languages["auto"])

    def name(self, code):
        return self.get(code).name

    def detect(self, text):
        """按字符脚本检测语言，返回 zh/ja/en，无法判断返回空串。

        优先假名(日文)，其次韩文/西里尔/阿拉伯/泰文(未支持则返回对应代码)，
        再按汉字与拉丁字母占比区分中文/英文。
        """
        if not text:
            return ""
        counts = {
            "kana": len(KANA_RE.findall(text)),
            "han": len(HAN_RE.findall(text)),
            "latin": len(LATIN_RE.findall(text)),
            "hangul": len(HANGUL_RE.findall(text)),
            "cyrillic": len(CYRILLIC_RE.findall(text)),
            "arabic": len(ARABIC_RE.findall(text)),
            "thai": len(THAI_RE.findall(text)),
        }
        if counts["kana"]:
            total_script = sum(counts.values())
            # 零星假名多半是 OCR 噪声（英文页误识别出个别假名），
            # 只有假名占比足够高时才判为日文。
            if counts["kana"] >= max(2, total_script * 0.15):
                return "ja"
        # 中文页常混有英文术语，汉字占比达到拉丁字母的 30% 即判为中文。
        # 日文纯汉字无法与中文区分，按中文处理。
        if counts["han"] and counts["han"] >= max(1, counts["latin"] * 0.3):
            return "zh"
        if counts["hangul"]:
            return "ko"
        if counts["cyrillic"]:
            return "ru"
        if counts["arabic"]:
            return "ar"
        if counts["thai"]:
            return "th"
        if counts["latin"]:
            return "en"
        return ""

    def resolve_source(self, value, texts=None):
        """解析源语言：auto/空 -> 从文本检测，检测失败回退 auto。"""
        value = (value or "auto").strip().lower()
        if value in ("auto", "detect", ""):
            detected = self.detect("".join(texts or []))
            return detected or "auto"
        return self.get(value).code

    def engine_code(self, code, engine):
        """返回指定引擎使用的语言代码；不支持返回 None。"""
        spec = self.get(code)
        if engine == "google":
            return spec.google_code
        if engine == "youdao":
            return spec.youdao_code
        if engine in ("llm", "opencode"):
            return spec.llm_name
        return spec.google_code

    def ocr_pack(self, source="auto", target="zh"):
        """推导 Tesseract 语言包。自动源语言使用中日英组合包。"""
        source = (source or "auto").strip().lower()
        if source in ("auto", "detect", ""):
            return "jpn+chi_sim+eng"
        pack = self.get(source).ocr_lang
        # 目标为中文时补 chi_sim，便于识别混排的少量中文
        target_spec = self.get(target or "zh")
        parts = [p for p in pack.split("+") if p]
        if target_spec.code == "zh" and "chi_sim" not in parts:
            parts.append("chi_sim")
        seen = []
        for p in parts:
            if p not in seen:
                seen.append(p)
        return "+".join(seen)

    def script_regex(self, source="auto"):
        """返回源语言对应的字符范围正则（用于低置信度行修复）。"""
        source = (source or "auto").strip().lower()
        if source in ("auto", "detect", ""):
            return f"[{CJK_LATIN_RANGE}]"
        return f"[{self.get(source).script_range}]"
