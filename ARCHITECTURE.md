# pdffanyi 项目架构与文件说明

高精度 PDF 翻译工具：把日文绘画教程 PDF 逐页渲染、OCR、过滤、翻译、擦除原文、重绘中文，最后合成新的 PDF。核心思路是 **“图片级覆盖重绘”**，因此输出 PDF 保留原版式和图片（文字不可选中）。

> 通用化重构后新增：`languages/`（语言注册表）、`profiles/`（general/comic 行业配置）、`glossary/`（术语表与占位保护）、`extract/`（数字文字层 + OCR 双路径）、`detect/`（语言/页眉页脚/可选版面检测）、`pdf_translate/textpdf.py`（可选可选中文本输出）。CLI 新增 `--source/--target/--profile/--glossary/--mode/--output-mode`。

---

## 1. 总体架构

```
┌─────────────────────────────────────────────────────────────────────┐
│                          CLI / 入口层                                │
│  pdf_translate/pipeline.py :: main()  (argparse)                     │
│  pdf_translate/pipeline.py :: _prompt_engine() (交互式选引擎)         │
└───────────────────────────────┬─────────────────────────────────────┘
                                │
┌───────────────────────────────▼─────────────────────────────────────┐
│                          编排层                                      │
│  pipeline.Pipeline.run()                                             │
│  渲染 → OCR → 低分修复 → 页面过滤 → 分行 → 批量翻译 → 擦除重绘 → 合成 │
│  断点续传 (meta.json + 每页 jpg)                                     │
└───┬──────────┬──────────┬──────────┬──────────┬──────────┬───────────┘
    │          │          │          │          │          │
┌───▼───┐ ┌────▼────┐ ┌───▼────┐ ┌───▼─────┐ ┌──▼─────┐ ┌──▼──────┐
│poppler│ │ OCR     │ │ Layout │ │ Filter  │ │Trans-  │ │Renderer │
│pdftoppm│ │Tesseract│ │group_  │ │Page     │ │lator   │ │擦除/绘制│
│pdfinfo│ │TSV 解析 │ │lines   │ │Filter   │ │4 引擎  │ │字体/颜色│
└───────┘ └─────────┘ └────────┘ └─────────┘ └────────┘ └────┬────┘
                                                             │
                                                    ┌────────▼────────┐
                                                    │  pdfwriter      │
                                                    │ 手工生成 PDF    │
                                                    └─────────────────┘
```

### 数据流

```
输入 PDF
  │ pdftoppm 渲染
  ▼
页面 PNG ──► Tesseract OCR (TSV) ──► OCRRegion[] ──► 低置信度裁图重识别
  │
  ▼
PageFilter.apply()/filter_lines()  ──► 保留的文本块 (插画/水印/气泡/UI 被过滤)
  │
  ▼
group_lines()  ──► TextLine[] (横排在前、竖排在后)
  │
  ▼
Translator.translate_lines()  ──► 中文译文[] (按批带上下文)
  │
  ▼
Renderer: 背景采样 → 前景擦除 → 文字颜色检测 → 字号适配 → 横/竖排绘制
  │
  ▼
每页 JPEG 落盘 (断点) ──► make_pdf() 合成 ──► 输出 PDF
```

---

## 2. 目录与文件说明

```
pdffanyi/
├── config.py                     # 全局配置：阈值、字体、引擎、手动区域表
├── requirements.txt              # Python 依赖
├── README.md                     # 功能特性、安装、用法、参数
├── 使用文档.md                    # 更详细的中文使用手册
├── ARCHITECTURE.md               # 本文件：架构与文件说明
├── .gitignore                    # 忽略缓存、输出、断点、密钥等
├── translate.log                 # 一次实际运行的日志（保留样本）
├── test_context.log              # 测试/小范围运行日志
├── test_context.pdf_checkpoints/ # 断点目录样本
│   ├── meta.json                 #   断点元信息（总页数/范围/dpi/已完成页）
│   └── p0001.png                 #   已渲染/已处理的页面图片
├── tests/
│   └── test_translator_llm.py    # 翻译器单测（Mock LLM/OpenCode 服务）
└── pdf_translate/                # 核心包
    ├── __init__.py               # 包导出（统一 API）
    ├── pipeline.py               # 主流程 + CLI + 断点续传 + OCR 修复
    ├── ocr_engine.py             # Tesseract OCR、TSV 解析、区域数据结构
    ├── layout.py                 # 文本行合并（横/竖排分组）
    ├── page_filter.py            # 页面/文本块过滤策略（核心复杂度所在）
    ├── translator.py             # 四种翻译引擎 + 批量/上下文/兜底
    ├── renderer.py               # 背景擦除、文字颜色、字号适配、绘制
    └── pdfwriter.py              # 纯 Python 手工生成图片型 PDF
```

### 根目录文件

| 文件 | 作用 |
|---|---|
| `config.py` | 集中配置。启动时读取 `.env.local`（仅 `LLM_` 前缀），定义 OCR 阈值、DPI、字号范围、插画区参数、手动跳过/强制翻译区域、水印规则、字体候选、各翻译引擎默认参数。 |
| `requirements.txt` | `rapidocr`、`pymupdf`、`pillow`、`openai`、`requests`、`numpy`。注意实际 OCR 走系统 `tesseract`，渲染走系统 `poppler`。 |
| `README.md` | 面向使用者的功能、安装、快速开始、参数表、引擎对比、工作流程。 |
| `使用文档.md` | 更完整的中文操作手册：环境、引擎、交互流程、断点续传、智能过滤等。 |
| `.gitignore` | 排除 `__pycache__`、`output/`、`*.pdf`、`_debug_*.png`、`*_checkpoints`、`.env.local` 等。 |
| `translate.log` / `test_context.log` | 运行日志样本，记录每页 OCR 框数、保留数、过滤统计、翻译行数。 |
| `test_context.pdf_checkpoints/` | 断点续传产物示例：`meta.json` 记录参数与已完成页，`p000N.*` 为每页图片。 |

---

## 3. 核心模块详解

### 3.1 `pdf_translate/pipeline.py` — 编排层 / CLI

- `_prompt_engine(config)`：stdin 是 TTY 时交互式选择引擎（google/youdao/llm/opencode），并收集 API key/base_url/model/opencode 地址。
- `Pipeline.__init__`：组装 `TesseractOCR`、`Translator`（可注入）、`PageFilter`。
- `Pipeline.run(...)`：完整流程。
  1. 校验 `pdftoppm`，用 `pdfinfo` 取总页数。
  2. 断点目录 = `<输出名>_checkpoints/`，读 `meta.json` 判断能否续传（参数不一致则清空）。
  3. 逐页：`pdftoppm` 渲染 PNG → OCR → `_rescue_low_conf` → `PageFilter.apply` → `group_lines` → `Translator.translate_lines` → `Renderer` 擦除并绘制。
  4. 每页保存 `p000N.jpg` 并更新 `meta.json`，最后 `make_pdf` 合成并删除断点目录。
- `_rescue_low_conf`：对置信度低、CJK 占比高、长度 ≥ 8 的行，裁图放大 2 倍重新 OCR，若更可信则替换。
- `_page_count` / `_render_page`：封装 `pdfinfo` / `pdftoppm`。
- `main()`：argparse 入口，支持 `--start/--end/--dpi/--lang/--psm/--debug/--fresh/--engine/--api-key/--base-url/--model/--fallback/--opencode-url`。

### 3.2 `pdf_translate/ocr_engine.py` — OCR

- `OCRRegion`：一条 OCR 结果。字段 `text`、`poly`（四点坐标）、`score`、`words`；由多边形派生 `x_min/y_min/x_max/y_max/width/height/center_y`。
  - `is_vertical()`：高 > 宽 × 1.5 视为竖排。
  - `bg_unique_colors(img_arr)`：统计文字框周边唯一颜色数，用于判断是否处在插画/照片上。
- `TesseractOCR(lang, psm)`：
  - `recognize(image_path, dpi)`：调用 `tesseract` 输出 TSV。
  - `_parse_tsv(tsv_path)`：解析词级结果，经 `_RegionBuilder` 合并成区域。
- `_RegionBuilder`：把同一行的单词按规则聚合成 `OCRRegion`。

### 3.3 `pdf_translate/layout.py` — 文本行布局

- `TextLine(regions)`：合并多个 `OCRRegion` 成一行，含合并文本、包围盒、`vertical`、`text_height`（横排取行高、竖排取列宽，用于字号）。
- `union_with(region)`：扩展行。
- `_overlap_ratio(...)`：纵向重叠比例。
- `_horizontal_gap(a, b)`：横排算水平距离、竖排算垂直距离。
- `group_lines(regions)`：合并规则——方向一致、纵向重叠 ≥ 0.6、间距 ≤ 0.5×行高（至少 24px）；输出横排 + 竖排，各自按位置排序。

### 3.4 `pdf_translate/page_filter.py` — 页面与文本过滤（最复杂）

- `PageDecision`：`is_illustration_page`、`kept`（保留文本块）、`stats`。
- `PageFilter(config, ...)`：大量可调阈值，支持 `add_classifier` 扩展页面分类器。
- `apply(img_arr, regions, page_no)`：入口。
  - 先按置信度/尺寸做基础过滤，统计背景复杂度、CJK 块数、长块数。
  - 命中分类器则整页判为插画页、跳过翻译。
  - 否则过滤艺术字、垃圾宽行，并按手动 `TOC_FORCE_REGIONS_MANUAL` 放行目录条目。
- `filter_lines(lines, img_arr, page_no)`：行级过滤，决定最终翻译集合。涉及：
  - `_is_watermark_text` / 水印带 `WATERMARK_BAND_PAGES`：版权水印不翻。
  - `_is_dialogue_bubble`：插画内对话气泡不翻。
  - `_is_ui_label`：软件截图面板短标签（受 `UI_LABEL_TRANSLATE` 控制）。
  - `_is_forced_toc_line`：目录页强制放行。
  - `_inside_skip_region` / `SKIP_REGIONS_MANUAL`：手动整行丢弃。
  - `_is_step_annotation` / `_is_band_title`：步序标注、彩色横条标题的放行判定。
  - `_art_regions` / `_detect_art_regions` / `_inside_art_region`：自动检测插画区域。
  - `_is_body_line`、`_column_groups`、`_column_stacks`：正文行、分栏与栏堆叠启发式。
  - `_is_art_text`、`_is_pure_kana_junk`、`_is_garbage_wide`、`_is_repeat_text`、`_strip_repeat_tail`：艺术字/乱码/重复文本清理。

### 3.5 `pdf_translate/translator.py` — 翻译引擎

- `Translator(engine, api_key, base_url, model, ...)`：支持 `google` / `youdao` / `llm` / `opencode`。
  - 无 API key 的 `llm` 自动回退 `google`。
  - `fallback_engine` 用于连续失败后切换（默认 opencode）。
- 单条翻译：`_translate_text`（重试/限流退避）、`_translate_google`（含镜像）、`_translate_youdao`、`_translate_llm`（OpenAI 兼容）、`_translate_opencode`（本机 serve）。
- 批量与上下文：`translate_lines`、`_translate_batch`、`_translate_text_with_context`、`_translate_llm_with_context`、`_translate_opencode_with_context`；LLM/OpenCode 保留最近约 36 行译文作上下文。
- `_parse_batch`：解析模型返回的 JSON 数组/字典/编号行/纯文本行四种格式，保证与输入行对齐。
- `_throttle` / `_is_limited` / `RATE_LIMIT_MARKERS`：请求节流与限流识别。

### 3.6 `pdf_translate/renderer.py` — 重绘渲染

- `FontManager`：按 `config.FONT_CANDIDATES` 找可渲染中文的字体并缓存。
- `Renderer(image)`：
  - `_sample_bg`：取文本框边缘像素中位数作背景色。
  - `erase` / `_erase_foreground` / `_is_text_box`：只擦除与原背景差异大的前景像素，保留线条/图片。
  - `text_color`：按背景亮度选择白字或黑字。
  - `measure_text_size` / `_ink_metrics` / `_fit_font`：测量与适配字号。
  - `draw_horizontal` / `draw_vertical` / `_wrap`：横排换行、竖排逐列绘制。
  - `sync`：numpy 数组回写 PIL Image。

### 3.7 `pdf_translate/pdfwriter.py` — PDF 合成

- `make_pdf(image_paths, output_path)`：不依赖第三方 PDF 库，手工写 PDF 对象（Catalog/Pages/Page/XObject/Content）、DCTDecode 内嵌 JPEG、生成 xref/trailer。按图片 DPI 计算页面尺寸（pt）。

### 3.8 `pdf_translate/__init__.py`

统一导出公共 API：`OCRRegion`、`TesseractOCR`、`TextLine`、`group_lines`、`Translator`、`FontManager`、`Renderer`、`PageDecision`、`PageFilter`、`Pipeline`。

---

## 4. 测试

`tests/test_translator_llm.py` 使用标准库 `http.server` 起 Mock 服务，覆盖：

- 批量解析的四种格式（JSON list/dict、编号行、纯文本行、空）。
- 无 key 回退 Google、LLM 参数设置、大批量拆分与行对齐。
- 缺行时切兜底引擎、system prompt 含编号要求。
- OpenCode 直连、LLM 失败切换 OpenCode、交互式选引擎逻辑。

运行（需 pytest）：

```bash
python3 -m pytest tests/ -q
```

---

## 5. 运行期产物与配置

| 产物 / 配置 | 位置 | 说明 |
|---|---|---|
| 输出 PDF | `-o` 指定，默认 `输入名_translated.pdf` | 整页图片型 PDF |
| 断点目录 | `<输出名>_checkpoints/` | `meta.json` + `p000N.jpg`，成功后自动删除 |
| 调试图 | `--debug` 时 `<workdir>/_debug_N.png` | 保留中间结果 |
| 密钥配置 | `.env.local`（gitignore） | 读取 `LLM_*` 环境变量 |
| 手动区域 | `config.py` 中多个 `*_MANUAL` / `*_BAND_PAGES` | 针对特定书页的精确跳过/强制翻译 |

`.env.local` 示例：

```bash
LLM_API_KEY=sk-xxxxxxxx
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-v4-flash
LLM_TEMPERATURE=0.2
LLM_REQUEST_GAP=1.2
LLM_FALLBACK_ENGINE=opencode
OPENCODE_URL=http://127.0.0.1:4096
OPENCODE_SERVER_PASSWORD=
```

---

## 6. 扩展点

- **新增翻译引擎**：在 `Translator` 增加 `_translate_xxx`，在 `_translate_text` / `translate_lines` 分派，并在 CLI `--engine choices` 中加入。
- **新增页面分类器**：`PageFilter.add_classifier(fn)`，`fn(img_arr, regions) -> bool`。
- **调整过滤规则**：优先改 `config.py` 的手动区域/水印/阈值，或扩 `PageFilter` 的启发式方法。
- **换 OCR**：实现与 `TesseractOCR.recognize(path, dpi) -> OCRRegion[]` 相同接口即可注入 `Pipeline(ocr=...)`。
- **换渲染/字体**：改 `config.FONT_CANDIDATES` 或替换 `Renderer`。

---

## 7. 已知限制

- 输出为整页图片 PDF，文字不可选中/复制，体积较大。
- 花体、手写标注、艺术字 OCR 识别率低。
- 纯图片页无文本块时原样透传。
- Google/Youdao 免费引擎无上下文，一词多义可能误译。
- 大量版式规则依赖针对特定书籍调参（`config.py` 中的手动区域表）。
