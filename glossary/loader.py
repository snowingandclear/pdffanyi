"""术语表与受保护文本。

术语表支持 CSV/JSON；翻译前把术语、网址、邮箱、代码等替换为占位符，
翻译后还原，避免免费引擎把专有名词或格式改坏。
"""

import csv
import json
import os
import re

DEFAULT_PROTECT_PATTERNS = [
    r"https?://[^\s)）]+",
    r"www\.[^\s)）]+",
    r"[\w.+-]+@[\w-]+\.[\w.-]+",
    r"`[^`\n]+`",
    r"\b[A-Za-z_][A-Za-z0-9_]*\([^\n()]*\)",
]


class Glossary:
    """源词 -> 目标词的术语表。"""

    def __init__(self, entries):
        self.entries = []
        for item in entries or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                item = {"source": item[0], "target": item[1]}
            if not isinstance(item, dict):
                continue
            source = str(item.get("source", "")).strip()
            target = str(item.get("target", "")).strip()
            if not source or not target:
                continue
            self.entries.append({
                "source": source,
                "target": target,
                "case_sensitive": bool(item.get("case_sensitive", False)),
                "note": item.get("note", ""),
            })
        # 长词优先，避免短词先替换掉长词的一部分
        self.entries.sort(key=lambda e: len(e["source"]), reverse=True)

    @classmethod
    def load(cls, path):
        if not path:
            return cls([])
        if not os.path.exists(path):
            raise FileNotFoundError(f"glossary not found: {path}")
        ext = os.path.splitext(path)[1].lower()
        if ext == ".json":
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data = data.get("entries", [])
            return cls(data)
        with open(path, encoding="utf-8-sig", newline="") as f:
            return cls(list(csv.DictReader(f)))

    def __len__(self):
        return len(self.entries)

    def protect(self, text):
        """替换命中的术语，返回 (受保护文本, {占位符: 目标词})。

        用单个交替正则一次替换全部术语，避免后续术语匹配到已插入的占位符。
        """
        if not text or not self.entries:
            return text or "", {}
        alternatives = []
        for entry in self.entries:
            escaped = re.escape(entry["source"])
            if entry["case_sensitive"]:
                alternatives.append(f"({escaped})")
            else:
                alternatives.append(f"(?i:{escaped})")
        pattern = re.compile("|".join(alternatives))
        mapping = {}

        def repl(match):
            raw = match.group(0)
            for idx, entry in enumerate(self.entries):
                if entry["case_sensitive"]:
                    hit = raw == entry["source"]
                else:
                    hit = raw.lower() == entry["source"].lower()
                if hit:
                    placeholder = f"⟦T{idx}⟧"
                    mapping[placeholder] = entry["target"]
                    return placeholder
            return raw

        return pattern.sub(repl, text), mapping

    def matched_entries(self, texts):
        """返回在给定文本中出现的术语（用于提示词注入）。"""
        hit = []
        joined = "\n".join(texts or [])
        for entry in self.entries:
            flags = 0 if entry["case_sensitive"] else re.IGNORECASE
            if re.search(re.escape(entry["source"]), joined, flags):
                hit.append(entry)
        return hit

    def prompt_block(self, texts=None, limit=60):
        entries = self.matched_entries(texts) if texts else self.entries
        if not entries:
            return ""
        lines = [
            f"- {e['source']} => {e['target']}" for e in entries[:limit]
        ]
        return "术语表（必须使用指定译法）：\n" + "\n".join(lines)


class TextProtector:
    """组合术语表与正则保护（URL/邮箱/代码等）。"""

    def __init__(self, glossary=None, patterns=None):
        self.glossary = glossary if isinstance(glossary, Glossary) else Glossary([])
        if patterns is None:
            patterns = DEFAULT_PROTECT_PATTERNS
        self.patterns = []
        for pattern in patterns or []:
            try:
                self.patterns.append(re.compile(pattern))
            except re.error:
                continue

    @classmethod
    def from_profile(cls, profile, glossary_path=None):
        glossary = Glossary.load(glossary_path or (profile.glossary if profile else None))
        patterns = list(getattr(profile, "protect_patterns", []) or [])
        return cls(glossary, patterns)

    def prepare(self, text):
        """返回 (受保护文本, 还原映射)。"""
        protected, mapping = self.glossary.protect(text)
        for idx, pattern in enumerate(self.patterns):
            def repl(match, _idx=idx):
                placeholder = f"⟦P{_idx}_{len(mapping)}⟧"
                mapping[placeholder] = match.group(0)
                return placeholder
            protected = pattern.sub(repl, protected)
        return protected, mapping

    @staticmethod
    def restore(text, mapping):
        if not text:
            return text
        result = text
        missing = []
        for placeholder, value in (mapping or {}).items():
            if placeholder in result:
                result = result.replace(placeholder, value)
            else:
                # 引擎可能把占位符整段丢掉；至少把原文/术语补回末尾
                missing.append(value)
        if missing:
            result = result.rstrip() + " " + " ".join(missing)
        return result

    def prompt_block(self, texts=None, limit=60):
        return self.glossary.prompt_block(texts, limit=limit)

    def __len__(self):
        return len(self.glossary)
