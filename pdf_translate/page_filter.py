import re

import numpy as np

from detect.boilerplate import (
    compile_patterns,
    in_margin,
    is_page_number,
    matches_any,
)
from pdf_translate.layout import group_lines

CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")


class PageDecision:
    """页面过滤结果"""

    def __init__(self, is_illustration_page, kept, stats, art_regions=None,
                 protected_regions=None):
        self.is_illustration_page = is_illustration_page
        self.kept = kept
        self.stats = stats
        self.art_regions = list(art_regions or [])
        self.protected_regions = list(protected_regions or [])

    def should_translate(self):
        return self.kept

    def __repr__(self):
        return (
            f"PageDecision(插画页={self.is_illustration_page}, "
            f"翻译块数={len(self.kept)}, stats={self.stats})"
        )


class PageFilter:
    """页面级文本过滤策略。

    可扩展点：
    - 自定义页面分类器（实现 classify(img_arr, regions) -> bool），
      通过 add_classifier 追加，任一命中即视为插画页
    - 默认使用背景复杂度 + 日文比例的分类器

    行为：
    - 插画页：整页跳过翻译（图中文字不作处理）
    - 正文页：过滤艺术字（拉丁/符号混排装饰文字）、
      插图/软件界面等嵌入图片中的文字后翻译
    """

    def __init__(self, config, bg_unique_threshold=800,
                 complex_ratio=0.7, cjk_ratio=0.85, long_ratio=0.175,
                 long_block_ratio=0.07, art_text=True,
                 text_width_ratio=0.11, anchor_width_ratio=0.22,
                 font_ratio_min=0.85,
                 font_ratio_max=1.6, bright_threshold=0.78,
                 group_align_tol=60, group_font_min=0.88,
                 group_bright_min=0.78, tail_bright_min=0.65,
                 group_span_min=0.08, vertical_span_min=0.15,
                 profile=None, translate_illustrations=None):
        self.config = config
        self.profile = profile
        self.general = bool(
            profile is not None
            and getattr(profile, "filter_mode", "general") != "comic"
        )
        if translate_illustrations is None:
            translate_illustrations = bool(
                getattr(profile, "translate_illustrations", True)
            )
        self.translate_illustrations = bool(translate_illustrations)
        self.bg_unique_threshold = bg_unique_threshold
        self.complex_ratio = complex_ratio
        self.cjk_ratio = cjk_ratio
        self.long_ratio = long_ratio
        self.long_block_ratio = long_block_ratio
        self.art_text = art_text
        self.text_width_ratio = text_width_ratio
        self.anchor_width_ratio = anchor_width_ratio
        self.font_ratio_min = font_ratio_min
        self.font_ratio_max = font_ratio_max
        self.bright_threshold = bright_threshold
        self.group_align_tol = group_align_tol
        self.group_font_min = group_font_min
        self.group_bright_min = group_bright_min
        self.tail_bright_min = tail_bright_min
        self.group_span_min = group_span_min
        self.vertical_span_min = vertical_span_min
        self.art_text_overlap_ratio = float(
            getattr(config, "ART_TEXT_OVERLAP_RATIO", 0.35)
        )
        self._classifiers = [self._default_classifier]
        self._art_regions_cache = {}
        self._art_extra = []

    def add_classifier(self, fn):
        """追加页面分类器 fn(img_arr, regions) -> bool"""
        self._classifiers.append(fn)
        return self

    def art_group_key(self, art_regions):
        """返回 group_lines 用的分组键：插画内/外文字不互相合并。"""
        if not art_regions:
            return None

        def key(region):
            for index, art in enumerate(art_regions):
                if self._region_in_art(region, [art]):
                    return index
            return -1

        return key

    def apply(self, img_arr, regions, page_no=None, art_regions=None,
              protected_regions=None):
        self._art_extra = list(art_regions or [])
        protected = list(protected_regions or [])
        basic = [
            r for r in regions
            if r.score >= self.config.OCR_CONFIDENCE_THRESHOLD
            and r.width >= 4 and r.height >= 4
        ]
        stats = {}
        if not basic:
            return PageDecision(False, [], stats, protected_regions=protected)
        total = len(basic)
        need_art = (
            not self.translate_illustrations or bool(self._art_extra)
        )
        art = (
            self._art_regions(img_arr, page_no) if need_art else []
        )
        if protected:
            basic = [
                r for r in basic if not self._region_in_art(r, protected)
            ]
            if not basic:
                stats["skipped_layout_text"] = (total, total)
                return PageDecision(
                    False, [], stats, art, protected
                )
        if art and not self.translate_illustrations:
            basic = [r for r in basic if not self._region_in_art(r, art)]
            if not basic:
                stats["skipped_illustration_text"] = (total, total)
                return PageDecision(False, [], stats, art, protected)
        bg_uniqs = [r.bg_unique_colors(img_arr) for r in basic]
        cjk_blocks = sum(1 for r in basic if CJK_RE.search(r.text))
        complex_blocks = sum(1 for u in bg_uniqs if u > self.bg_unique_threshold)
        stats["complex_background"] = (complex_blocks, total)
        stats["cjk_blocks"] = (cjk_blocks, total)
        page_dim = max(float(img_arr.shape[0]), float(img_arr.shape[1]))
        long_blocks = sum(
            1 for r in basic
            if max(r.width, r.height) > self.long_ratio * page_dim
            and len(r.text) >= 8
        )
        stats["long_blocks"] = (long_blocks, total)

        group_key = self.art_group_key(list(art) + protected)

        if self.general:
            kept = [r for r in basic if (r.text or "").strip()]
            lines = self._filter_lines_general(
                group_lines(kept, group_key=group_key), img_arr, page_no
            )
            if not self.translate_illustrations:
                lines = self._filter_illustration_lines(
                    lines, img_arr, page_no
                )
            kept = [r for line in lines for r in line.regions]
            stats["general_kept"] = (len(kept), total)
            if not self.translate_illustrations:
                stats["skipped_illustration_text"] = (
                    total - len(kept), total
                )
            return PageDecision(False, kept, stats, art, protected)

        if not self.translate_illustrations:
            for classifier in self._classifiers:
                if classifier(img_arr, basic, stats):
                    return PageDecision(True, [], stats, art, protected)

        kept = [
            r for r in basic
            if (self.translate_illustrations or not self._is_art_text(r.text))
            and len(r.text) >= 2
            and not self._is_garbage_wide(r, img_arr)
        ]
        force = list(getattr(self.config, "TOC_FORCE_REGIONS_MANUAL", {}).get(
            page_no, []))
        if force:
            for r in basic:
                if r in kept:
                    continue
                if self._inside_skip_region(r, force):
                    kept.append(r)
        for r in kept:
            stripped = self._strip_repeat_tail(r.text)
            if stripped:
                r.text = stripped
            if r.text and self._is_pure_kana_junk(r.text):
                r.text = ""
        kept = [r for r in kept if r.text]
        stats["skipped_illustration_text"] = (total - len(kept), total)
        lines = self.filter_lines(
            group_lines(kept, group_key=group_key), img_arr, page_no
        )
        kept = [r for line in lines for r in line.regions]
        stats["skipped_embedded_text"] = (
            total - len(kept), total
        )
        return PageDecision(False, kept, stats, art, protected)

    def filter_lines(self, lines, img_arr, page_no=None):
        """过滤嵌入图片中的文字（插画标注/软件界面/面板标签等）。

        判定依据（正文特征，命中任一即保留）：
        - 横排：
          1) 行宽 >= 页面宽度 text_width_ratio（11%）——长句正文
          2) 属于对齐读列（x_min 对齐且 y 相邻 >= 3 行、
             字号与亮度均达标）
          3) 字号在正文中位字号 font_ratio_min..max 且背景为亮纸
             （所在读列字号不偏小）
          4) 段首/段中延续短行（字号与亮度达标）
          5) 段末短行（亮度与读列字号达标，或以助词/词尾收束）
        - 竖排：纵向跨度 >= 页面高度 vertical_span_min（15%）
        软件界面/插画中的文字短小、密排、背景偏灰多色，
        与白纸黑字的正文长句在以上特征上可区分。

        人物对话气泡（插画/线稿区的短句）直接跳过不翻译，
        见 _is_dialogue_bubble（阈值走 config.DIALOGUE_*）。

        针对截图旁/插图上的孤立的标注（如 SAI 界面步骤标注
        「①「ファイル」メニュー選択《」），追加正文锚规则：
        中等宽度行（text_width_ratio ~ anchor_width_ratio）必须
        与同栈中的正文宽行（>= anchor_width_ratio）相连，或属于
        >= 3 行且纵向跨幅 >= group_span_min 的真实读列；
        孤立的短行不得因单行字号规则或「ます」结尾而被放行。

        最后一关：彩色插画区域（原画/大图）内的文字一律不翻。
        """
        if not lines:
            return lines
        if self.general:
            return self._filter_lines_general(lines, img_arr, page_no)
        self._ui_all_lines = [l for l in lines if not l.vertical]
        h_med = sorted(l.text_height for l in lines)[len(lines) // 2]
        page_h, page_w = img_arr.shape[:2]
        stacks = self._column_stacks(lines, page_w)
        groups = self._column_groups(
            [l for l in lines if not l.vertical], img_arr
        )
        out = []
        force = list(
            getattr(self.config, "TOC_FORCE_REGIONS_MANUAL", {}).get(
                page_no, [])
        )
        for line in lines:
            if self._is_watermark_text(line):
                continue
            if self._is_forced_toc_line(line, force):
                out.append(line)
                continue
            if self._is_forced_ui_region_line(
                    line, page_no, img_arr, page_h, page_w):
                out.append(line)
                continue
            if (
                not self.translate_illustrations
                and self._is_dialogue_bubble(line, img_arr, page_w)
            ):
                continue
            if not self._is_body_line(line, h_med, img_arr, page_h, page_w,
                                      groups, stacks):
                w_ratio = (line.x_max - line.x_min) / max(page_w, 1)
                bright = self._line_brightness(line, img_arr)
                if (getattr(self.config, "UI_LABEL_TRANSLATE", False)
                        and self._is_ui_label(line, img_arr, out)):
                    out.append(line)
                elif self._is_step_annotation(line, w_ratio, bright):
                    out.append(line)
                continue
            out.append(line)
        art = [] if self.translate_illustrations else self._art_regions(
            img_arr, page_no
        )
        if art:
            ui_ids = {id(l) for l in out
                      if self._is_forced_toc_line(l, force)
                      or self._is_forced_ui_region_line(
                          l, page_no, img_arr, page_h, page_w)}
            out = [l for l in out
                   if id(l) in ui_ids
                   or not self._inside_art_region(l, art, img_arr, page_w)]
        skip = list(getattr(self.config, "SKIP_REGIONS_MANUAL", {}).get(page_no, []))
        watermark = getattr(self.config, "WATERMARK_BAND_PAGES", {}).get(
            page_no, [])
        if watermark:
            skip.extend(watermark)
        if skip:
            ui_ids = {id(l) for l in out
                      if self._is_forced_toc_line(l, force)
                      or self._is_forced_ui_region_line(
                          l, page_no, img_arr, page_h, page_w)}
            out = [l for l in out
                   if id(l) in ui_ids
                   or not self._inside_skip_region(l, skip)]
        return out

    def _filter_illustration_lines(self, lines, img_arr, page_no=None):
        """通用文档跳过插图/图表内文字，保留正文。"""
        if not lines:
            return lines
        page_h, page_w = img_arr.shape[:2]
        self._ui_all_lines = [line for line in lines if not line.vertical]
        art = self._art_regions(img_arr, page_no)
        out = []
        for line in lines:
            if self._is_hyphen_continuation(line, lines):
                out.append(line)
                continue
            if self._is_dialogue_bubble(line, img_arr, page_w):
                continue
            if art and self._inside_art_region(line, art, img_arr, page_w):
                continue
            out.append(line)
        return out

    @staticmethod
    def _is_hyphen_continuation(line, lines):
        """判断短行是否为上一行连字符换行的延续。"""
        text = (line.text or "").strip()
        if not text or line.vertical:
            return False
        for prev in lines:
            if prev is line or prev.vertical:
                continue
            prev_text = (prev.text or "").strip()
            if not prev_text.endswith("-"):
                continue
            gap = line.y_min - prev.y_max
            if not (0 <= gap <= max(6, 0.6 * line.text_height)):
                continue
            if abs(prev.x_min - line.x_min) <= max(
                30, 0.5 * line.text_height
            ):
                return True
        return False

    def _filter_lines_general(self, lines, img_arr, page_no=None):
        """通用文档过滤：只清理页眉页脚、页码、水印与空行。

        与 comic 规则不同，这里不判断插画/对话气泡/UI，正文全部保留。
        """
        if not lines:
            return lines
        profile = self.profile
        page_h, page_w = img_arr.shape[:2]
        header_ratio = float(
            profile.option("header_ratio", 0.07) if profile else 0.07
        )
        footer_ratio = float(
            profile.option("footer_ratio", 0.07) if profile else 0.07
        )
        page_number_regex = (
            profile.option("page_number_regex", "") if profile else ""
        )
        watermark_res = compile_patterns(
            profile.option("watermark_patterns", []) if profile else []
        )
        translate_hf = bool(
            getattr(profile, "translate_headers_footers", False)
        )
        translate_wm = bool(
            getattr(profile, "translate_watermarks", False)
        )
        skip_regions = []
        if profile is not None and page_no is not None:
            skip_regions = (profile.skip_regions or {}).get(page_no, [])
        out = []
        for line in lines:
            text = (line.text or "").strip()
            if not text:
                continue
            if skip_regions and self._inside_skip_region(line, skip_regions):
                continue
            if is_page_number(text, page_number_regex):
                continue
            if not translate_wm and matches_any(text, watermark_res):
                continue
            if not translate_hf:
                cy = (line.y_min + line.y_max) / 2
                if in_margin(cy, page_h, header_ratio, footer_ratio) and len(text) <= 80:
                    continue
            out.append(line)
        return out

    def _is_forced_ui_region_line(self, line, page_no, img_arr, page_h, page_w):
        """通用截图/对话框文字区自动识别（不依赖页码配置）。

        截图里的文字行（如 Photoshop 新建文件对话框、SAI 面板）
        通常成簇出现：若干行纵向紧邻形成面板文字块，背景是面板
        底色（亮度较正文低、统一）。OCR 常把一句话拦腰拆成多行
        （「…の画|面を作成する場合は…」），逐行会被「孤立短行」
        /「对话气泡」规则误丢，故按“面板块”整体强制放行翻译。

        判定（全部满足才强制，避免误伤插画装饰字）：
        - 横排、行高在 24~190 px、含 ≥2 个日文字符（排除页码噪声）
        - 行属于某纵向面板块：块内 ≥4 行，行间空隙 ≤ 2.2 倍中位
          行高，块纵向跨度 ≥ 4 倍中位行高（抓紧的说明文字块）
        - 块内行平均亮度 < 0.88（面板底色，非纯白纸正文）
        - 块内存在至少 1 条中等宽行（宽 ≥ 6% 页宽，说明文字）
        """
        if line.vertical:
            return False
        text = (line.text or "").strip()
        if len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff]", text)) < 2:
            return False
        h = line.text_height
        if not (24 <= h <= 190):
            return False
        bright = self._line_brightness(line, img_arr)
        if bright >= 0.88:
            return False
        pool = list(self._ui_all_lines)
        hmed = sorted(l.text_height for l in pool)[len(pool) // 2] or h
        # 纵向紧邻组建块：与 line 纵向相邻（空隙 ≤ 2.2*hmed）的行
        panel = [l for l in pool
                 if not l.vertical
                 and 24 <= l.text_height <= 190
                 and -0.5 * hmed <= (l.y_min - line.y_max)
                 and (line.y_min - l.y_max) <= 2.2 * hmed]
        if len(panel) < 4:
            return False
        span = (max(l.y_max for l in panel)
                - min(l.y_min for l in panel))
        if span < 4 * hmed:
            return False
        if not any(
            (l.x_max - l.x_min) / max(page_w, 1) >= 0.06
            for l in panel
        ):
            return False
        mean_bright = sum(
            self._line_brightness(l, img_arr) for l in panel
        ) / max(len(panel), 1)
        return mean_bright < 0.88

    def _is_watermark_text(self, line):
        """版权水印文字特征（如「素材工坊 www.cgartist.net」）。

        原文水印字串匹配 config.WATERMARK_TEXT_PATTERNS（正则，
        部分匹配即跳过）——文本特征命中表示这是明确的站点水印，
        不论画质如何都该跳过。
        """
        text = (line.text or "").strip()
        if not text:
            return False
        for pat in getattr(self.config, "WATERMARK_TEXT_PATTERNS", []):
            if re.search(pat, text, re.IGNORECASE):
                return True
        return False

    def _is_dialogue_bubble(self, line, img_arr, page_w):
        """人物对话气泡短句启发式：短句且所在背景复杂 → 不翻译。

        气泡文字特征：短句（<= DIALOGUE_MAX_LEN）、行宽窄（非正文
        宽行）、背景复杂（文字周围唯一颜色数高 = 插画/照片/线稿，
        非白纸）。白纸正文的段首/段尾短行背景简单，不受影响。
        阈值走 config.DIALOGUE_*。

        例外：若短行属于截图对话框/面板文字簇（见
        _is_forced_ui_region_line），则不视为气泡——截图里的说明
        文字常被 OCR 拦腰拆成短行，需要保留翻译。
        """
        text = (line.text or "").strip()
        if not text:
            return False
        if len(text) > getattr(self.config, "DIALOGUE_MAX_LEN", 14):
            return False
        if not line.regions:
            return False
        w_ratio = (line.x_max - line.x_min) / max(page_w, 1)
        if (w_ratio >= self.anchor_width_ratio
                and self._line_brightness(line, img_arr) >= 0.70):
            return False
        if self._is_forced_ui_region_line(
                line, None, img_arr, img_arr.shape[0], page_w):
            return False
        bg_uniq = max(
            (r.bg_unique_colors(img_arr) for r in line.regions), default=0
        )
        return bg_uniq > getattr(self.config, "DIALOGUE_BG_UNIQUE", 180)

    def _is_ui_label(self, line, img_arr, kept):
        """界面标签兜底: 插画/截图旁的按钮、面板短标签原位保留翻译。

        要求: 纯假名/汉字(无拉丁数字符号)、可读字号、对比度尚可,
        且与保留的正文行无重叠(避免盖住正文)。
        """
        text = line.text
        if not text or len(text) < 2 or len(text) > 12:
            return False
        if re.search(
            r"[^\u3040-\u30ff\u3400-\u9fff\u30fc|・/〔〕【】{}()（）]",
            text,
        ):
            return False
        h = line.text_height
        if h < 22 or h > 160:
            return False
        if line.x_max - line.x_min > 900:
            return False
        if self._line_brightness(line, img_arr) < 0.50:
            return False
        if self._ends_body_suffix(text) and h < 60:
            return False
        if self._overlaps_kept(line, kept):
            return False
        return True

    def _art_regions(self, img_arr, page_no=None):
        """彩色插画区域检测（原画/大图），缓存按页。

        流程: 降采样 -> 饱和度掩码 -> 二值膨胀 -> 连通域 ->
        面积 >= ART_REGION_MIN_AREA 的组件即插画区。
        阈值/开关在 config（ART_REGION_*）；若某个页在
        ART_REGIONS_MANUAL 中配置了区域，则手动区优先
        （替换自动检测），新页面只需改 config 无需改代码。

        数字 PDF 的内嵌图片框（apply 的 art_regions 参数）会合并进
        自动检测结果；覆盖整页的扫描图按最大占比过滤，不影响正文。

        手动区先优先，避免把大截图/工具条误判为插画。
        """
        if not getattr(self.config, "ART_REGION_ENABLED", True):
            return []
        extra = list(self._art_extra)
        if page_no in self._art_regions_cache and not extra:
            return self._art_regions_cache[page_no]
        manual = getattr(self.config, "ART_REGIONS_MANUAL", {}).get(
            page_no)
        if manual is not None:
            # 手动区优先，替换自动检测与 PDF 图片框。
            regions = list(manual)
            extra = []
        else:
            regions = self._detect_art_regions(img_arr)
            if getattr(self.config, "ART_GRAY_ENABLED", False):
                regions = regions + self._detect_gray_regions(img_arr)
            regions = self._merge_extra_art(regions, extra, img_arr)
        if not extra:
            self._art_regions_cache[page_no] = regions
        return regions

    def _merge_extra_art(self, regions, extra, img_arr):
        """把 PDF 内嵌图片框合并为插画区，过滤过小/整页图。"""
        if not extra or not getattr(self.config, "PDF_IMAGE_AS_ART", True):
            return regions
        h, w = img_arr.shape[:2]
        page_area = max(h * w, 1)
        min_area = float(getattr(self.config, "PDF_IMAGE_MIN_AREA", 40000))
        max_ratio = float(getattr(self.config, "PDF_IMAGE_MAX_RATIO", 0.55))
        out = list(regions)
        for box in extra:
            try:
                x0, y0, x1, y1 = [int(round(float(v))) for v in box]
            except (TypeError, ValueError):
                continue
            x0, y0 = max(x0, 0), max(y0, 0)
            x1, y1 = min(x1, w), min(y1, h)
            if x1 <= x0 or y1 <= y0:
                continue
            area = (x1 - x0) * (y1 - y0)
            if area < min_area or area > page_area * max_ratio:
                continue
            out.append((x0, y0, x1, y1))
        return out

    def _region_in_art(self, region, art_regions):
        """region 是否属于插画区：中心落入或重叠面积占比达标。"""
        if not art_regions:
            return False
        x0 = max(int(region.x_min), 0)
        y0 = max(int(region.y_min), 0)
        x1 = max(int(region.x_max), x0 + 1)
        y1 = max(int(region.y_max), y0 + 1)
        area = max((x1 - x0) * (y1 - y0), 1)
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        for ax0, ay0, ax1, ay1 in art_regions:
            if ax0 <= cx <= ax1 and ay0 <= cy <= ay1:
                return True
            ix0, iy0 = max(x0, ax0), max(y0, ay0)
            ix1, iy1 = min(x1, ax1), min(y1, ay1)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            if (ix1 - ix0) * (iy1 - iy0) / area >= self.art_text_overlap_ratio:
                return True
        return False

    def _detect_art_regions(self, img_arr):
        step = getattr(self.config, "ART_REGION_STEP", 8)
        sat_th = getattr(self.config, "ART_REGION_SAT", 0.22)
        min_mx = getattr(self.config, "ART_REGION_MIN_MX", 0.12)
        dilate = getattr(self.config, "ART_REGION_DILATE", 1)
        min_area = getattr(self.config, "ART_REGION_MIN_AREA", 300000)
        rgb = img_arr[::step, ::step].astype(np.float32) / 255.0
        mx = rgb.max(axis=2)
        mn = rgb.min(axis=2)
        sat = np.where(mx > min_mx, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
        mask = sat > sat_th
        for _ in range(dilate):
            n = np.zeros_like(mask)
            n[1:, :] |= mask[:-1, :]
            n[:-1, :] |= mask[1:, :]
            n[:, 1:] |= mask[:, :-1]
            n[:, :-1] |= mask[:, 1:]
            mask |= n
        return self._mask_to_regions(mask, step)

    def _detect_gray_regions(self, img_arr):
        """可选灰度/线稿检测：低饱和暗色连续大块。默认关闭。"""
        if not getattr(self.config, "ART_GRAY_ENABLED", False):
            return []
        step = getattr(self.config, "ART_REGION_STEP", 8)
        rgb = img_arr[::step, ::step].astype(np.float32) / 255.0
        mx = rgb.max(axis=2)
        mn = rgb.min(axis=2)
        sat = np.where(mx > 0.12, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
        gray = rgb.mean(axis=2)
        mask = (
            sat < getattr(self.config, "ART_GRAY_MAX_SAT", 0.12)
        ) & (gray < getattr(self.config, "ART_GRAY_DARK", 0.72))
        for _ in range(getattr(self.config, "ART_GRAY_DILATE", 1)):
            n = np.zeros_like(mask)
            n[1:, :] |= mask[:-1, :]
            n[:-1, :] |= mask[1:, :]
            n[:, 1:] |= mask[:, :-1]
            n[:, :-1] |= mask[:, 1:]
            mask |= n
        return self._mask_to_regions(mask, step)

    def _mask_to_regions(self, mask, step):
        """把降采样二值掩码转成页面坐标矩形列表。"""
        h, w = mask.shape
        lab = np.zeros((h, w), dtype=np.int32)
        cur = 0
        for y in range(h):
            for x in range(w):
                if not mask[y, x] or lab[y, x]:
                    continue
                cur += 1
                lab[y, x] = cur
                stack = [(y, x)]
                while stack:
                    cy, cx = stack.pop()
                    if cy > 0 and mask[cy - 1, cx] and not lab[cy - 1, cx]:
                        lab[cy - 1, cx] = cur
                        stack.append((cy - 1, cx))
                    if cy < h - 1 and mask[cy + 1, cx] and not lab[cy + 1, cx]:
                        lab[cy + 1, cx] = cur
                        stack.append((cy + 1, cx))
                    if cx > 0 and mask[cy, cx - 1] and not lab[cy, cx - 1]:
                        lab[cy, cx - 1] = cur
                        stack.append((cy, cx - 1))
                    if cx < w - 1 and mask[cy, cx + 1] and not lab[cy, cx + 1]:
                        lab[cy, cx + 1] = cur
                        stack.append((cy, cx + 1))
        regions = []
        min_area = getattr(self.config, "ART_REGION_MIN_AREA", 300000)
        max_ratio = getattr(self.config, "ART_REGION_MAX_RATIO", 0.55)
        page_area = max(h * w * step * step, 1)
        for i in range(1, cur + 1):
            ys, xs = np.where(lab == i)
            area = len(xs) * step * step
            if area < min_area:
                continue
            r = (int(xs.min() * step), int(ys.min() * step),
                 int(xs.max() * step + step), int(ys.max() * step + step))
            if ((r[2] - r[0]) * (r[3] - r[1])
                    > page_area * max_ratio):
                continue
            regions.append(r)
        return regions

    def _inside_art_region(self, line, art_regions, img_arr=None,
                       page_w=None):
        """行内任一 region 属于插画区即视为插画内文字。

        不再只看整行中心点，也不再对“又宽又亮”的行放行：
        后者会把插画里的大字误判为正文，正是 skip 失效的原因之一。
        """
        if not art_regions:
            return False
        regions = getattr(line, "regions", None) or [line]
        return any(
            self._region_in_art(region, art_regions)
            for region in regions
        )

    def _is_forced_toc_line(self, line, force_regions):
        """目录/索引页强制翻译: 行框完整包含于手动框区内即放行。

        仅对横排行、含 ≥4 个字符、且非纯数字/拉丁/符号(OCR 幻影)
        的行生效, 避免把页码与噪声翻译出来。
        """
        if not force_regions or line.vertical:
            return False
        if not self._inside_skip_region(line, force_regions):
            return False
        text = (line.text or "").strip()
        if len(text) < 4:
            return False
        if re.fullmatch(r"[0-9A-Za-z\s\-—….,.%/+&'\":;!?()（）]+", text):
            return False
        if self._is_repeat_text(text):
            return False
        return True

    @staticmethod
    def _inside_skip_region(line, skip_regions):
        """行框完整包含于手动跳过区内才丢弃（区框较紧，避免误伤边缘正文）"""
        return any(
            x0 <= line.x_min and y0 <= line.y_min
            and line.x_max <= x1 and line.y_max <= y1
            for x0, y0, x1, y1 in skip_regions
        )

    def _is_step_annotation(self, line, w_ratio, bright):
        """页面背景上的步序/圈注（插画与截图旁的说明性短标注）。

        区别于截图内面板文本：行框在页面背景上，为白底、中等
        宽度、带圈序号或动词收尾。阈值走 config.STEP_ANNOTATION_*。
        """
        text = line.text
        if not text or line.vertical:
            return False
        if not (3 <= len(text) <= 26):
            return False
        if not (30 <= line.text_height <= 180):
            return False
        if not (0.05 <= w_ratio <= 0.35):
            return False
        if bright < getattr(self.config, "STEP_ANNOTATION_BRIGHT_MIN", 0.72):
            return False
        if re.match(
            r"^[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳●○◎]",
            text,
        ):
            return True
        return bool(re.search(
            r"(しました|ました|します|しています|しました。|します。"
            r"|なさい|ください|しよう|選択|設定|作成|変更|削除|追加"
            r"|確認|描く|塗る|開く)$",
            text,
        ))

    def _is_band_title(self, line, w_ratio, bright):
        """彩色横条上的章节大标题（白字/亮字，非白底）。

        区别于界面窗口标题栏/面板行：要求超宽、字号大、
        有可见亮字、日文占比足，阈值见 config.BAND_TITLE_*
        """
        min_h = getattr(self.config, "BAND_TITLE_MIN_H", 100)
        min_bright = getattr(self.config, "BAND_TITLE_MIN_BRIGHT", 0.18)
        min_score = getattr(self.config, "BAND_TITLE_MIN_CJK_SCORE", 0.45)
        if w_ratio < getattr(self.config, "BAND_TITLE_MIN_W_RATIO", 0.22):
            return False
        if line.text_height < min_h or bright < min_bright:
            return False
        total = max(len(line.text), 1)
        score = (
            len(re.findall(r"[\u3400-\u9fff]", line.text)) * 2
            + len(re.findall(r"[\u3040-\u30ff]", line.text))
        ) / total
        return score >= min_score

    @staticmethod
    def _overlaps_kept(line, kept):
        for k in kept:
            x_lo = max(line.x_min, k.x_min)
            x_hi = min(line.x_max, k.x_max)
            y_lo = max(line.y_min, k.y_min)
            y_hi = min(line.y_max, k.y_max)
            if x_lo < x_hi and y_lo < y_hi:
                inter = (x_hi - x_lo) * (y_hi - y_lo)
                area = max((line.x_max - line.x_min) * (line.y_max - line.y_min), 1)
                if inter / area > 0.4:
                    return True
        return False

    def _column_groups(self, lines, img_arr):
        """按 x_min 容差与 y 邻近把横排行聚成读列（正文段落/面板列）"""
        groups = []
        for line in sorted(lines, key=lambda l: (l.x_min, l.y_min)):
            placed = False
            for g in groups:
                if abs(line.x_min - g["x_ref"]) > self.group_align_tol:
                    continue
                gap_tol = 2.5 * max(
                    line.text_height, g["h_med"] or line.text_height
                )
                if line.y_min <= g["y_max"] and line.y_max >= g["y_min"]:
                    near = True
                else:
                    below_gap = line.y_min - g["y_max"]
                    above_gap = g["y_min"] - line.y_max
                    near = (0 <= below_gap <= gap_tol
                            or 0 <= above_gap <= gap_tol)
                if near:
                    g["lines"].append(line)
                    g["y_min"] = min(g["y_min"], line.y_min)
                    g["y_max"] = max(g["y_max"], line.y_max)
                    placed = True
                    break
            if not placed:
                groups.append({
                    "x_ref": line.x_min,
                    "lines": [line],
                    "h_med": 0,
                    "y_min": line.y_min,
                    "y_max": line.y_max,
                })
        for g in groups:
            hs = sorted(l.text_height for l in g["lines"])
            g["h_med"] = hs[len(hs) // 2]
            g["bright_med"] = sorted(
                self._line_brightness(l, img_arr) for l in g["lines"]
            )[len(g["lines"]) // 2]
            g["y_min"] = min(l.y_min for l in g["lines"])
            g["y_max"] = max(l.y_max for l in g["lines"])
        return groups

    def _find_group(self, line, groups):
        for g in groups:
            if any(member is line for member in g["lines"]):
                return g
        return None

    def _column_stacks(self, lines, page_w):
        """按纵向邻接把横排行聚成文栈（同一段落/标注的连续行）。

        相邻判定：x 范围重叠 >= 较短行宽的一半，且纵向间距
        <= 3 倍行高（允许轻微行框交叠）。用于判断某行是否
        与正文宽行（>= anchor_width_ratio）处于同一段文字流。
        """
        stacks = []
        for line in sorted(lines, key=lambda l: l.y_min):
            if line.vertical:
                continue
            placed = None
            for s in stacks:
                prev = s["lines"][-1]
                x_lo = max(line.x_min, prev.x_min)
                x_hi = min(line.x_max, prev.x_max)
                if x_hi <= x_lo:
                    continue
                short_w = min(line.x_max - line.x_min,
                              prev.x_max - prev.x_min)
                if (x_hi - x_lo) / max(short_w, 1) < 0.5:
                    continue
                gap = line.y_min - prev.y_max
                if -0.5 * line.text_height <= gap <= 3.0 * max(
                        line.text_height, prev.text_height):
                    placed = s
                    break
            if placed is not None:
                placed["lines"].append(line)
            else:
                stacks.append({"lines": [line]})
        for s in stacks:
            s_max = max(l.x_max - l.x_min for l in s["lines"])
            s["max_w_ratio"] = s_max / max(page_w, 1)
        return stacks

    def _find_stack(self, line, stacks):
        for s in stacks:
            if any(member is line for member in s["lines"]):
                return s
        return None

    def _is_body_line(self, line, h_med, img_arr, page_h, page_w, groups,
                      stacks):
        if self._is_repeat_text(line.text):
            return False
        if line.vertical:
            v_span = (line.y_max - line.y_min) / max(page_h, 1)
            return v_span >= self.vertical_span_min
        line_w = line.x_max - line.x_min
        w_ratio = line_w / max(page_w, 1)
        h_ratio = line.text_height / max(h_med, 1)
        bright = self._line_brightness(line, img_arr)
        group = self._find_group(line, groups)
        stack = self._find_stack(line, stacks)
        anchored = stack is not None and stack["max_w_ratio"] >= self.anchor_width_ratio
        if w_ratio >= self.text_width_ratio:
            if bright >= 0.70:
                if (w_ratio >= self.anchor_width_ratio
                        or anchored
                        or self._is_read_column(group, page_h)):
                    return True
            if self._is_band_title(line, w_ratio, bright):
                return True
        g_h_ratio = None
        if group is not None:
            g_h_ratio = group["h_med"] / max(h_med, 1)
            if (len(group["lines"]) >= 3
                    and g_h_ratio >= self.group_font_min
                    and group["bright_med"] >= self.group_bright_min):
                return True
            idx = group["lines"].index(line)
            last = len(group["lines"]) - 1
            prev = group["lines"][idx - 1] if idx > 0 else None
            gap = line.y_min - prev.y_max if prev else None
            if 0 <= idx <= last - 1:
                if (h_ratio >= 0.70
                        and bright >= self.bright_threshold
                        and ((prev is not None and gap < 1.6 * line.text_height)
                             or (prev is None
                                 and (anchored
                                      or self._is_read_column(group, page_h))))):
                    return True
            elif idx == last and len(group["lines"]) > 1:
                span_ok = ((group["y_max"] - group["y_min"]) / max(page_h, 1)
                           >= self.group_span_min)
                if (h_ratio >= 0.55
                        and bright >= self.tail_bright_min
                        and g_h_ratio >= 0.7
                        and span_ok
                        and (gap is None or gap > 1.5 * line.text_height
                             or self._ends_body_suffix(line.text))):
                    return True
        if (self.font_ratio_min <= h_ratio <= self.font_ratio_max
                and bright >= self.bright_threshold):
            if len(group["lines"]) >= 2:
                if (g_h_ratio is None or g_h_ratio >= 0.7) and (
                        anchored or self._is_read_column(group, page_h)):
                    return True
            elif 0.9 <= h_ratio <= 1.25 and bright >= 0.80:
                if anchored:
                    return True
        return False

    def _is_read_column(self, group, page_h):
        if group is None or len(group["lines"]) < 3:
            return False
        return ((group["y_max"] - group["y_min"]) / max(page_h, 1)
                >= self.group_span_min)

    def _is_garbage_wide(self, r, img_arr, page_w=None):
        """插画/截图上的 OCR 幻觉: 超宽框却只有极短纯汉字文本。

        例如把整幅插画识别成个 2 字框(「国有」), 行宽占页超 10%
        但文本极短且无假名/标点。要求框异常高(正常正文行高的
        数倍, 说明框住了整块插画而非一行字), 正常文字行
        (行高 1-2% 页高)与超大标题(>15% 页高)均豁免。
        """
        page_w = page_w or max(img_arr.shape[1], 1)
        w_ratio = (r.x_max - r.x_min) / page_w
        h_ratio = r.height / max(img_arr.shape[0], 1)
        if w_ratio < 0.10 or not (1 <= len(r.text) <= 4):
            return False
        if not (0.06 <= h_ratio < 0.15):
            return False
        if re.search(r"[。！？!?、，,;.:：（）()「」『』【】［］]", r.text):
            return False
        if self._line_brightness(r, img_arr) < 0.70:
            return False
        return True

    @staticmethod
    def _strip_repeat_tail(text, min_len=6):
        """剥离 OCR 把目录点线/装饰线误识的幻影尾部。

        点线幻影的特征: 尾部从真条目结束位置起连续无汉字,
        由片假名/重复假名组成(如「線画の作成コーニュレアアルにアニュー...」
        →「線画の作成」)。真实正文常以汉字、句读或常见动词收尾,
        带这些结尾的尾部不剥离。
        """
        if len(text) < min_len + 2:
            return text
        tail = ""
        for ch in reversed(text):
            if ch.isspace():
                continue
            if ch in "。！？!?、，,.;;:：（）()「」『』【】［］":
                break
            if "\u4e00" <= ch <= "\u9fff":
                break
            tail = ch + tail
        if len(tail) < min_len:
            return text
        if re.search(
            r"(ます|です|ました|して|した|している|していた|たい|て|た|ね|よ|か|な|ん|る|い)$",
            tail,
        ):
            return text
        prefix = text[: len(text) - len(tail)]
        if not prefix or prefix[-1] < "\u4e00" or prefix[-1] > "\u9fff":
            return text
        kat = len(re.findall(r"[\u30a0-\u30ff\u30fc]", tail))
        bigrams = [tail[i:i + 2] for i in range(len(tail) - 1)]
        repetitive = bool(bigrams) and len(set(bigrams)) / len(bigrams) <= 0.85
        if kat >= 2 or repetitive:
            return prefix
        return text

    @staticmethod
    def _is_repeat_text(text, min_len=15, max_unique_ratio=0.75):
        """装饰边框/插图文字 OCR 幻觉：长行中重复假名/符号二元组占比过高。

        目录缩略图边框、插画装饰线等被 OCR 识别为大量重复字符
        （如「にににだどどここ」），正文长句的二元组几乎不重复。
        例外：行内出现两个以上的不同圈序号（④…⑤…）说明是
        多段圈注被并成一行（重复的是正常短语），不是幻觉。
        """
        if len(text) < min_len:
            return False
        if len(set(re.findall(r"[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]",
                              text))) >= 2:
            return False
        bigrams = [text[i:i + 2] for i in range(len(text) - 1)]
        if not bigrams:
            return False
        return len(set(bigrams)) / len(bigrams) <= max_unique_ratio

    @staticmethod
    def _ends_body_suffix(text):
        return bool(re.search(
            r"(しました|ました|します|です|ます|した|なさい|ください"
            r"|。|、|を|に|て|で|た|は|が)$",
            text,
        ))

    @staticmethod
    def _line_brightness(line, img_arr):
        h, w = img_arr.shape[:2]
        x0 = max(line.x_min, 0)
        x1 = min(line.x_max, w)
        y0 = max(line.y_min, 0)
        y1 = min(line.y_max, h)
        if x1 <= x0 or y1 <= y0:
            return 0.0
        win = img_arr[y0:y1, x0:x1]
        return float((win.mean(axis=2) > 200).mean())

    def _default_classifier(self, img_arr, basic, stats):
        complex_blocks, total = stats["complex_background"]
        cjk_blocks, _ = stats["cjk_blocks"]
        long_blocks, _ = stats["long_blocks"]
        if not (
            complex_blocks / total > self.complex_ratio
            and cjk_blocks / total < self.cjk_ratio
            and long_blocks / total < self.long_block_ratio
        ):
            return False
        page_w = max(img_arr.shape[1], 1)
        body_candidates = [
            r for r in basic
            if (r.x_max - r.x_min) >= self.text_width_ratio * page_w
            and len(CJK_RE.findall(r.text)) >= 8
        ]
        if body_candidates:
            for r in body_candidates:
                r_ratio = (r.y_max - r.y_min) / max(img_arr.shape[0], 1)
                if (r_ratio <= 0.08
                        and self._line_brightness(r, img_arr) >= 0.25):
                    return False
        return True

    @staticmethod
    def _is_pure_kana_junk(text, min_len=8):
        """整段纯假名且无汉字/拉丁/数字的长串 = 目录点线等 OCR 幻影。"""
        if len(text) < min_len:
            return False
        for ch in text:
            if not ("\u3040" <= ch <= "\u30ff" or ch == "\u30fc"):
                return False
        return True

    @staticmethod
    def _is_art_text(text):
        """装饰/艺术字特征：以拉丁字母或符号为主、日文占比过低的文本。

        正文行可能夹带少量拉丁/数字（如「B5/350dpi」「OK」），
        只要日文（汉字+假名）占比较足即可视为正文。
        """
        if not text:
            return True
        cjk = len(CJK_RE.findall(text))
        kana = len(re.findall(r"[\u3040-\u30ff]", text))
        latin = len(re.findall(r"[A-Za-z]", text))
        total = max(len(text), 1)
        if cjk / total >= 0.5:
            return False
        if kana / total >= 0.5:
            return False
        if (cjk + kana) / total >= 0.35 and latin / total < 0.4:
            return False
        if latin / total >= 0.4:
            runs = re.findall(r"[\u3040-\u30ff\u3400-\u9fff]+", text)
            if runs and len(max(runs, key=len)) >= 4:
                return False
            return True
        return True