import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from shutil import which

from PIL import Image
import numpy as np

from detect.layout import build_layout_detector
from extract.router import ExtractionRouter
from glossary.loader import Glossary
from languages.registry import LanguageRegistry
from pdf_translate.layout import group_lines
from pdf_translate.ocr_engine import OCRRegion, TesseractOCR
from pdf_translate.page_filter import PageFilter
from pdf_translate.pdfwriter import make_pdf
from pdf_translate.renderer import FontManager, Renderer
from pdf_translate.textpdf import write_text_pdf
from pdf_translate.translator import Translator
from profiles.loader import load_profile


def _prompt_engine(config):
    """stdin 为 TTY 时交互式选择翻译引擎, 并输入各 AI 引擎的 key。"""
    while True:
        print("选择翻译引擎:")
        print("  1) google      免费, 无需 key")
        print("  2) youdao      免费, 无需 key")
        print("  3) llm         OpenAI 兼容 API (如 DeepSeek)")
        print("  4) opencode    本机 opencode serve")
        try:
            choice = input("请输入编号 (回车默认 3): ").strip()
        except EOFError:
            return {}
        if choice == "":
            choice = "3"
        if choice in ("1", "2", "3", "4"):
            break
        print("无效输入, 请重试")
    kwargs = {"engine": {"1": "google", "2": "youdao", "3": "llm", "4": "opencode"}[choice]}
    if choice in ("1", "2"):
        return kwargs
    if choice == "3":
        default_key = getattr(config, "LLM_API_KEY", "")
        if default_key:
            print(f"检测到 .env.local 已有 key (……{default_key[-4:]})")
        key = input("AI API Key (回车使用已有配置, 留空随后回退 google): ").strip()
        if not key and default_key:
            key = default_key
        base = input(
            f"base_url (回车: {getattr(config, 'LLM_BASE_URL', 'https://api.deepseek.com')}): "
        ).strip()
        model = input(
            f"model (回车: {getattr(config, 'LLM_MODEL', 'deepseek-v4-flash')}): "
        ).strip()
        kwargs["api_key"] = key
        kwargs["base_url"] = base or getattr(config, "LLM_BASE_URL", "")
        kwargs["model"] = model or getattr(config, "LLM_MODEL", "")
    elif choice == "4":
        port = input("opencode serve 地址 (回车: 127.0.0.1:4096): ").strip()
        if port:
            kwargs["opencode_url"] = (
                port if port.startswith("http") else f"http://{port}"
            )
    return kwargs


class Pipeline:
    """PDF翻译主流程: 渲染→OCR→过滤→翻译→重绘→合成PDF"""

    def __init__(self, config, ocr=None, translator=None, page_filter=None,
                 source=None, target=None, profile=None, extractor=None,
                 mode=None, glossary=None, output_mode="image",
                 illustrations=None, layout_detector=None):
        """初始化翻译管道

        Args:
            config: 配置对象
            ocr: OCR引擎实例
            translator: 翻译器实例
            page_filter: 页面过滤器实例
            source: 源语言 (auto/zh/ja/en), 默认取 Profile/config
            target: 目标语言, 默认取 Profile/config
            profile: Profile 对象或名称/路径
            extractor: 自定义提取路由
            mode: 提取模式 auto/digital/ocr/hybrid
            glossary: 术语表路径或 Glossary
            output_mode: image(默认) / text(数字PDF可选中文本)
            illustrations: 插图内文字 None=按Profile / True=翻译 / False=保留原文
            layout_detector: 版面检测器实例或 none/pdf/docling/paddle；
                             None=按 Profile.layout_detector
        """
        self.config = config
        self.languages = LanguageRegistry()
        if profile is None or isinstance(profile, str):
            profile = load_profile(profile or "general")
        self.profile = profile
        if layout_detector is None:
            layout_detector = getattr(profile, "layout_detector", "none")
        if isinstance(layout_detector, str):
            self.layout_detector = build_layout_detector(layout_detector)
        else:
            self.layout_detector = layout_detector
        self.source = (
            source
            or profile.default_source(getattr(config, "DEFAULT_SOURCE", "auto"))
        )
        self.target = target or profile.target_language or getattr(
            config, "DEFAULT_TARGET", "zh"
        )
        self.output_mode = output_mode or "image"
        self.mode = mode or profile.extraction
        self.ocr = ocr or TesseractOCR(
            lang=self.languages.ocr_pack(self.source, self.target)
        )
        self.fonts = FontManager(profile.font_candidates or None)
        if glossary is None:
            glossary = Glossary.load(profile.glossary) if profile.glossary else None
        elif isinstance(glossary, str):
            glossary = Glossary.load(glossary)
        self.glossary = glossary
        if translator is None:
            engine = getattr(config, "TRANSLATE_ENGINE", "google")
            kwargs = {
                "engine": engine,
                "api_key": getattr(config, "LLM_API_KEY", ""),
                "base_url": getattr(config, "LLM_BASE_URL", ""),
                "model": getattr(config, "LLM_MODEL", ""),
                "temperature": getattr(config, "LLM_TEMPERATURE", 0.2),
                "fallback_engine": getattr(config, "LLM_FALLBACK_ENGINE", ""),
                "opencode_url": getattr(config, "OPENCODE_URL", ""),
                "opencode_user": getattr(config, "OPENCODE_USER", ""),
                "opencode_pass": getattr(config, "OPENCODE_PASS", ""),
                "source": self.source,
                "target": self.target,
                "glossary": glossary,
                "protect_patterns": profile.protect_patterns,
                "prompt_role": profile.prompt_role,
                "prompt_extra": profile.prompt_extra,
            }
            if engine == "llm":
                kwargs["max_batch_chars"] = getattr(
                    config, "LLM_MAX_BATCH_CHARS", None
                )
                kwargs["max_batch_lines"] = getattr(
                    config, "LLM_MAX_BATCH_LINES", None
                )
            self.translator = Translator(**kwargs)
        else:
            self.translator = translator
        self.page_filter = page_filter or PageFilter(
            profile.filter_config(config), profile=profile,
            translate_illustrations=illustrations,
        )
        self.router = extractor or ExtractionRouter(
            profile, self.ocr, mode=self.mode,
            output_mode=self.output_mode,
        )

    def run(self, pdf_path, output_path, pages=None, dpi=None, debug=False,
            workdir=None, fresh=False, mode=None, output_mode=None):
        """执行PDF翻译主流程

        Args:
            pdf_path: 输入PDF路径
            output_path: 输出PDF路径
            pages: 页码范围 (start, end)
            dpi: 渲染分辨率
            debug: 是否保存调试图
            workdir: 工作目录
            fresh: 是否强制重新翻译 (忽略断点)
        """
        if mode:
            self.mode = mode
            self.router.mode = mode
        self.output_mode = output_mode or self.output_mode
        if hasattr(self.router, "allow_hybrid"):
            self.router.allow_hybrid = self.output_mode != "text"
        dpi = dpi or self.config.RENDER_DPI
        if not which("pdftoppm"):
            raise RuntimeError("poppler not installed: pkg install poppler")
        total = self._page_count(pdf_path)
        page_indexes = list(range(total))
        if pages:
            start, end = pages
            page_indexes = [i for i in page_indexes if start - 1 <= i <= end - 1]
        workdir = workdir or os.path.dirname(os.path.abspath(output_path)) or "."
        os.makedirs(workdir, exist_ok=True)
        # 断点续传: 每页产物落盘到 <输出名>_checkpoints/, 中断后重跑同参数自动续传
        ck_dir = self._checkpoint_dir(output_path)
        done = set()
        if not fresh:
            loaded = self._load_checkpoint(ck_dir, total, pages, dpi, self._checkpoint_meta())
            if loaded is None and os.path.exists(ck_dir):
                print(f"[checkpoint] 参数不匹配, 丢弃旧断点: {ck_dir}", flush=True)
                shutil.rmtree(ck_dir, ignore_errors=True)
            else:
                done = loaded or set()
                done = {
                    p for p in done
                    if os.path.exists(os.path.join(ck_dir, f"p{p + 1:04d}.jpg"))
                }
                if done:
                    print(
                        f"[checkpoint] 续传: 跳过 {len(done)}/{len(page_indexes)} 页"
                        f" ({', '.join(str(p + 1) for p in sorted(done)[:8])}{'...' if len(done) > 8 else ''})",
                        flush=True,
                    )
        elif os.path.exists(ck_dir):
            shutil.rmtree(ck_dir, ignore_errors=True)
        os.makedirs(ck_dir, exist_ok=True)
        text_pages = {}
        if self.output_mode == "text":
            for p in done:
                items = self._load_text_page(ck_dir, p + 1)
                if items is not None:
                    text_pages[p + 1] = items
            done = {p for p in done if (p + 1) in text_pages}
        self._save_checkpoint(ck_dir, total, pages, dpi, done, self._checkpoint_meta())
        jpegs = sorted(
            (os.path.join(ck_dir, f"p{p + 1:04d}.jpg") for p in done),
            key=lambda x: int(os.path.basename(x)[1:5]),
        )
        try:
            for page_no in page_indexes:
                if page_no in done:
                    print(f"[page {page_no + 1}] 已缓存, 跳过", flush=True)
                    continue
                print(f"\n[page {page_no + 1}/{total}] rendering...", flush=True)
                png_path = self._render_page(pdf_path, page_no + 1, dpi, ck_dir)
                print(f"[page {page_no + 1}] extracting...", flush=True)
                img = Image.open(png_path).convert("RGB")
                content = self.router.extract(
                    pdf_path, page_no + 1, dpi,
                    png_path=png_path, image=img,
                )
                regions = content.regions
                if (
                    self.output_mode == "text"
                    and content.source != "digital"
                    and regions
                ):
                    raise RuntimeError(
                        "text 输出模式要求所有有文字的页均为数字文字层; "
                        f"第 {page_no + 1} 页识别为 {content.source}, 请改用 "
                        "--output-mode image 或 --mode digital"
                    )
                if content.source in ("ocr", "hybrid"):
                    regions = self._rescue_low_conf(regions, img, dpi)
                print(
                    f"[page {page_no + 1}] extract={content.source} "
                    f"({len(regions)} boxes, {content.text_chars} chars)",
                    flush=True,
                )
                img_arr = np.asarray(img)
                art_boxes = []
                if hasattr(self.router, "art_boxes"):
                    art_boxes = self.router.art_boxes(
                        pdf_path, page_no + 1, dpi
                    )
                layout_boxes = self._detect_layout_boxes(
                    img_arr, pdf_path, page_no + 1, dpi
                )
                protected = [
                    tuple(box.bbox) for box in layout_boxes
                    if box.protected
                ]
                decision = self.page_filter.apply(
                    img_arr, regions, page_no + 1, art_regions=art_boxes,
                    protected_regions=protected,
                )
                kept = decision.kept
                stats = decision.stats
                stats_str = ", ".join(
                    f"{k}={v[0]}/{v[1]}" for k, v in stats.items()
                )
                print(
                    f"[page {page_no + 1}] kept {len(kept)} "
                    f"(插画页={decision.is_illustration_page}, {stats_str})",
                    flush=True,
                )
                lines = group_lines(
                    kept,
                    group_key=self.page_filter.art_group_key(
                        list(decision.art_regions)
                        + list(decision.protected_regions)
                    ),
                )
                if lines:
                    page_source = self.source
                    if page_source in ("auto", "", None):
                        page_source = self.languages.detect(
                            "".join(line.text for line in lines)
                        ) or "auto"
                    print(
                        f"[page {page_no + 1}] translating {len(lines)} lines "
                        f"(src={page_source})...",
                        flush=True,
                    )
                    translated = self.translator.translate_lines(
                        [line.text for line in lines], source=page_source
                    )
                    missing = sum(1 for zh in translated if not zh)
                    if missing:
                        print(
                            f"[page {page_no + 1}] 警告: {missing}/{len(lines)} 行翻译失败, "
                            f"该页将保留原文",
                            flush=True,
                        )
                    if self.output_mode == "text":
                        items = self._text_items(lines, translated)
                        text_pages[page_no + 1] = items
                        self._save_text_page(ck_dir, page_no + 1, items)
                    else:
                        protect_regions = list(
                            decision.protected_regions
                        )
                        if not self.page_filter.translate_illustrations:
                            protect_regions.extend(decision.art_regions)
                        renderer = Renderer(
                            img, fonts=self.fonts,
                            min_font_size=self.profile.min_font_size,
                            max_font_size=self.profile.max_font_size,
                            protect_regions=protect_regions or None,
                        )
                        for line, zh in zip(lines, translated):
                            if not zh:
                                continue
                            if debug:
                                print(f"    {line.text}  =>  {zh}")
                            first = line.regions[0] if line.regions else None
                            orig_color = getattr(first, "color", None)
                            fill = orig_color or renderer.text_color(
                                line.x_min, line.y_min,
                                line.x_max, line.y_max,
                            )
                            text_height = getattr(first, "font_size", None)
                            if not text_height:
                                text_height = line.text_height
                                measured = renderer.measure_text_size(
                                    line.x_min, line.y_min,
                                    line.x_max, line.y_max,
                                    vertical=line.vertical,
                                )
                                if measured:
                                    text_height = measured
                            words = [
                                w for r in line.regions for w in r.words
                            ]
                            renderer.erase(
                                line.x_min, line.y_min,
                                line.x_max, line.y_max,
                                words=words,
                            )
                            if line.vertical:
                                renderer.draw_vertical(
                                    zh, line.x_min, line.y_min,
                                    line.x_max, line.y_max,
                                    fill=fill, text_height=text_height,
                                )
                            else:
                                renderer.draw_horizontal(
                                    zh, line.x_min, line.y_min,
                                    line.x_max, line.y_max,
                                    fill=fill, text_height=text_height,
                                )
                        renderer.sync()
                        img = renderer.image
                        if debug:
                            dbg = os.path.join(
                                workdir, f"_debug_{page_no + 1}.png"
                            )
                            img.save(dbg)
                            print(f"[page {page_no + 1}] debug: {dbg}")
                if self.output_mode == "text" and (page_no + 1) not in text_pages:
                    text_pages[page_no + 1] = []
                    self._save_text_page(ck_dir, page_no + 1, [])
                jpeg_path = os.path.join(ck_dir, f"p{page_no + 1:04d}.jpg")
                img.save(jpeg_path, format="JPEG", quality=88, dpi=(dpi, dpi))
                jpegs.append(jpeg_path)
                done.add(page_no)
                self._save_checkpoint(ck_dir, total, pages, dpi, done, self._checkpoint_meta())
                os.remove(png_path)
            if self.output_mode == "text":
                write_text_pdf(
                    pdf_path, output_path, text_pages,
                    self.fonts.font_path,
                )
            else:
                jpegs.sort(
                    key=lambda path: int(
                        os.path.basename(path)[1:5]
                    )
                )
                make_pdf(jpegs, output_path)
            shutil.rmtree(ck_dir, ignore_errors=True)
        finally:
            try:
                self.router.close()
            except Exception:
                pass
            if self.layout_detector is not None:
                try:
                    self.layout_detector.close()
                except Exception:
                    pass
        print(f"\nDONE: {output_path} ({len(jpegs)} pages)")

    def _detect_layout_boxes(self, img_arr, pdf_path, page_no, dpi):
        """调用可选版面检测；失败时仅记录并回退（返回空列表）。"""
        if self.layout_detector is None:
            return []
        try:
            return self.layout_detector.detect(
                img_arr, pdf_path=pdf_path, page_no=page_no, dpi=dpi
            ) or []
        except Exception as e:
            print(
                f"[page {page_no}] layout 检测失败，回退阶段1: "
                f"{str(e)[:100]}",
                flush=True,
            )
            return []

    @staticmethod
    def _checkpoint_dir(output_path):
        """获取断点目录路径"""
        return os.path.join(
            os.path.dirname(os.path.abspath(output_path)),
            os.path.basename(output_path) + "_checkpoints",
        )

    def _checkpoint_meta(self):
        """影响断点兼容性的参数指纹。"""
        glossary = self.glossary
        entries = getattr(glossary, "entries", []) if glossary else []
        glossary_hash = hashlib.sha1(
            json.dumps(entries, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest() if entries else ""
        profile_hash = hashlib.sha1(
            json.dumps(
                self.profile.to_dict(), sort_keys=True,
                ensure_ascii=False, default=str,
            ).encode("utf-8")
        ).hexdigest()
        return {
            "extractor": "hybrid-v1",
            "mode": self.mode,
            "output_mode": self.output_mode,
            "illustrations": getattr(
                self.page_filter, "translate_illustrations", None
            ),
            "profile": self.profile.name,
            "profile_hash": profile_hash,
            "source": self.source,
            "target": self.target,
            "engine": getattr(self.translator, "engine", ""),
            "glossary": len(entries),
            "glossary_hash": glossary_hash,
        }

    @staticmethod
    def _save_checkpoint(ck_dir, total, pages, dpi, done, extra=None):
        """保存断点信息到 meta.json"""
        import json
        meta = {
            "total": total,
            "start": pages[0] if pages else None,
            "end": pages[1] if pages else None,
            "dpi": dpi,
            "done": sorted(done),
        }
        meta.update(extra or {})
        meta_path = os.path.join(ck_dir, "meta.json")
        tmp = meta_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(meta, f)
        os.replace(tmp, meta_path)

    @staticmethod
    def _load_checkpoint(ck_dir, total, pages, dpi, extra=None):
        """断点 meta 与当前参数一致时返回已完成页码集合, 否则返回 None。"""
        import json
        meta_path = os.path.join(ck_dir, "meta.json")
        if not os.path.exists(meta_path):
            return None
        try:
            with open(meta_path, encoding="utf-8") as f:
                m = json.load(f)
        except (OSError, ValueError):
            return None
        if (
            m.get("total") != total
            or m.get("dpi") != dpi
            or m.get("start") != (pages[0] if pages else None)
            or m.get("end") != (pages[1] if pages else None)
        ):
            return None
        for key, value in (extra or {}).items():
            if m.get(key) != value:
                return None
        return set(m.get("done", []))

    @staticmethod
    def _save_text_page(ck_dir, page_no, items):
        import json
        path = os.path.join(ck_dir, f"p{page_no:04d}.json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False)
        os.replace(tmp, path)

    @staticmethod
    def _load_text_page(ck_dir, page_no):
        import json
        path = os.path.join(ck_dir, f"p{page_no:04d}.json")
        if not os.path.exists(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    @staticmethod
    def _text_items(lines, translated):
        """把译文整理成可写入文字层 PDF 的数据。"""
        items = []
        for line, text in zip(lines, translated):
            if not text:
                continue
            first = line.regions[0] if line.regions else None
            boxes = [
                getattr(r, "bbox_pt", None) for r in (line.regions or [])
            ]
            boxes = [b for b in boxes if b]
            if not boxes:
                continue
            bbox = (
                min(b[0] for b in boxes),
                min(b[1] for b in boxes),
                max(b[2] for b in boxes),
                max(b[3] for b in boxes),
            )
            items.append({
                "bbox": [float(v) for v in bbox],
                "text": text,
                "font_size": float(
                    getattr(first, "font_size_pt", None)
                    or line.text_height or 10
                ),
                "color": list(getattr(first, "color", (0, 0, 0)) or (0, 0, 0)),
                "vertical": bool(line.vertical),
            })
        return items

    def _rescue_low_conf(self, regions, img, dpi):
        """低置信度OCR结果修复: 裁图放大重识别

        对置信度低但包含源语言字符的长行, 裁出放大2倍后重新OCR,
        如果新结果更可信则替换原结果。
        """
        import re as _re

        script_re = _re.compile(self.languages.script_regex(self.source))
        threshold = self.profile.option(
            "OCR_CONFIDENCE_THRESHOLD",
            getattr(self.config, "OCR_CONFIDENCE_THRESHOLD", 0.55),
        )
        out = []
        rescued = 0
        for r in regions:
            if r.score >= threshold:
                out.append(r)
                continue
            text = r.text.strip()
            if not text or len(text) < 8:
                out.append(r)
                continue
            if len(script_re.findall(text)) / len(text) < 0.5:
                out.append(r)
                continue
            crop = img.crop((r.x_min, r.y_min, r.x_max, r.y_max))
            crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                crop_path = f.name
            crop.save(crop_path)
            try:
                resc = self.ocr.recognize(crop_path, dpi=dpi * 2)
            finally:
                os.remove(crop_path)
            better = [
                x for x in resc
                if len(x.text) >= len(text) * 0.8
                and x.score > r.score
            ]
            if better:
                best = max(better, key=lambda x: x.score)
                new_region = OCRRegion(
                    best.text, r.poly.tolist(), best.score, words=best.words
                )
                new_region.min_word_conf = min(r.min_word_conf, best.min_word_conf)
                out.append(new_region)
                rescued += 1
                print(
                    f"[page] 重识别救回 1 行: {best.score:.0f}: {best.text[:30]}",
                    flush=True,
                )
            else:
                out.append(r)
        if rescued:
            print(f"[page] 低分行重识别救回 {rescued} 行", flush=True)
        return out

    @staticmethod
    def _page_count(pdf_path):
        """获取PDF总页数"""
        result = subprocess.run(
            ["pdfinfo", pdf_path], capture_output=True, text=True
        )
        for line in result.stdout.splitlines():
            if line.startswith("Pages:"):
                return int(line.split(":")[1].strip())
        return 0

    @staticmethod
    def _render_page(pdf_path, page_num, dpi, out_dir):
        """渲染PDF单页为PNG图片"""
        prefix = os.path.join(out_dir, f"p{page_num:04d}")
        subprocess.run(
            [
                "pdftoppm", "-f", str(page_num), "-l", str(page_num),
                "-r", str(dpi), "-png", "-singlefile",
                pdf_path, prefix,
            ],
            check=True,
            capture_output=True,
        )
        return prefix + ".png"


def main():
    """命令行入口: 解析参数并启动翻译"""
    import argparse

    import config

    parser = argparse.ArgumentParser(description="High-precision PDF translator")
    parser.add_argument("input", help="input PDF path")
    parser.add_argument("-o", "--output", default=None, help="output PDF path")
    parser.add_argument("--start", type=int, default=None, help="start page (1-based)")
    parser.add_argument("--end", type=int, default=None, help="end page (1-based)")
    parser.add_argument("--dpi", type=int, default=config.RENDER_DPI)
    languages = LanguageRegistry()
    parser.add_argument(
        "--lang",
        default=None,
        help="OCR 语言包 (默认按 --source 推导, 如 auto=jpn+chi_sim+eng)",
    )
    parser.add_argument(
        "--source",
        default=None,
        choices=["auto"] + languages.codes(),
        help="源语言 (默认取 Profile, 一般 auto 自动检测)",
    )
    parser.add_argument(
        "--target",
        default=None,
        choices=languages.codes(),
        help="目标语言 (默认取 Profile, 一般 zh)",
    )
    parser.add_argument(
        "--profile", default="general",
        help="行业/文档配置: general/comic 或 JSON/YAML 路径",
    )
    parser.add_argument(
        "--profile-override", default=None,
        help="单文档 Profile 覆盖文件 (JSON/YAML)",
    )
    parser.add_argument(
        "--glossary", default=None,
        help="术语表路径 (CSV/JSON), 覆盖 Profile.glossary",
    )
    parser.add_argument(
        "--mode", default=None,
        choices=["auto", "digital", "ocr", "hybrid"],
        help="文本提取模式 (默认取 Profile)",
    )
    parser.add_argument(
        "--output-mode", default="image",
        choices=["image", "text"],
        help="image=图片覆盖(默认), text=数字PDF可选中文本",
    )
    parser.add_argument(
        "--illustrations",
        default="auto",
        choices=["auto", "translate", "skip"],
        help="插图内文字: auto=按Profile, translate=翻译, skip=保留原文",
    )
    parser.add_argument("--psm", type=int, default=11)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument(
        "--fresh", action="store_true",
        help="丢弃已有断点从第 1 页重新翻译 (默认: 有断点自动续传)",
    )
    parser.add_argument(
        "--engine",
        default=None,
        choices=["google", "youdao", "llm", "opencode"],
        help="翻译引擎 (覆盖 config.TRANSLATE_ENGINE)",
    )
    parser.add_argument(
        "--api-key", default=None, help="AI 引擎 API Key (覆盖 .env.local)"
    )
    parser.add_argument(
        "--base-url", default=None, help="AI 引擎 OpenAI 兼容接口地址"
    )
    parser.add_argument("--model", default=None, help="AI 引擎模型名")
    parser.add_argument(
        "--fallback",
        default=None,
        choices=["opencode", "none"],
        help="主引擎失败后的兜底引擎 (默认 opencode)",
    )
    parser.add_argument(
        "--opencode-url", default=None, help="opencode serve 地址"
    )
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"input not found: {args.input}")
        sys.exit(1)
    output = args.output or os.path.splitext(args.input)[0] + "_translated.pdf"
    if os.path.isdir(output):
        output = os.path.join(
            output, os.path.splitext(os.path.basename(args.input))[0] + "_translated.pdf"
        )
    pages = None
    if args.start or args.end:
        pages = (args.start or 1, args.end or 10 ** 9)
    profile = load_profile(args.profile, args.profile_override)
    source = args.source or profile.default_source(
        getattr(config, "DEFAULT_SOURCE", "auto")
    )
    target = args.target or profile.target_language or getattr(
        config, "DEFAULT_TARGET", "zh"
    )
    glossary_path = args.glossary or profile.glossary
    glossary = Glossary.load(glossary_path) if glossary_path else None
    illustrations = None
    if args.illustrations != "auto":
        illustrations = args.illustrations == "translate"
    ocr_lang = args.lang or languages.ocr_pack(source, target)
    ocr = TesseractOCR(lang=ocr_lang, psm=args.psm)
    kwargs = {}
    interactive = False
    try:
        interactive = sys.stdin.isatty()
    except Exception:
        interactive = False
    if interactive and not (
        args.engine
        or args.api_key
        or args.base_url
        or args.model
        or args.fallback
        or args.opencode_url
    ):
        kwargs.update(_prompt_engine(config) or {})
    if args.engine:
        kwargs["engine"] = args.engine
    if args.api_key:
        kwargs["api_key"] = args.api_key
        kwargs.setdefault("engine", getattr(config, "TRANSLATE_ENGINE", "llm"))
    if args.base_url or (args.api_key and getattr(config, "LLM_BASE_URL", "")):
        kwargs["base_url"] = args.base_url or getattr(config, "LLM_BASE_URL", "")
    if args.model:
        kwargs["model"] = args.model
    if args.fallback:
        kwargs["fallback_engine"] = (
            args.fallback if args.fallback != "none" else ""
        )
    if args.opencode_url:
        kwargs["opencode_url"] = args.opencode_url
    if kwargs.get("engine") == "llm":
        kwargs["max_batch_chars"] = getattr(config, "LLM_MAX_BATCH_CHARS", None)
        kwargs["max_batch_lines"] = getattr(config, "LLM_MAX_BATCH_LINES", None)
    translator = None
    if kwargs:
        kwargs["source"] = source
        kwargs["target"] = target
        kwargs["glossary"] = glossary
        kwargs["protect_patterns"] = profile.protect_patterns
        kwargs["prompt_role"] = profile.prompt_role
        kwargs["prompt_extra"] = profile.prompt_extra
        translator = Translator(**kwargs)
    pipeline = Pipeline(
        config, ocr, translator=translator,
        source=source, target=target, profile=profile,
        mode=args.mode, glossary=glossary,
        output_mode=args.output_mode,
        illustrations=illustrations,
    )
    pipeline.run(
        args.input,
        output,
        pages=pages,
        dpi=args.dpi,
        debug=args.debug,
        fresh=args.fresh,
        mode=args.mode,
        output_mode=args.output_mode,
        workdir=os.path.dirname(os.path.abspath(output)),
    )


if __name__ == "__main__":
    main()