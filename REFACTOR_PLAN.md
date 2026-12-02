# pdffanyi 通用化重构方案

> 目标：从「日文绘画教程专用」升级为「中/日/英源语言 + 中文目标 + 数字PDF/扫描件双路径 + 行业 Profile/术语表驱动」的通用 PDF 翻译器。
>
> 本方案只描述改造设计，确认后再动代码。

## 实施状态（已落地）

- 阶段 1 完成：`languages/registry.py`；`--source/--target`；按页语言检测；OCR 包推导；低分修复按源语言脚本。
- 阶段 2 完成：`profiles/loader.py` + `general`/`comic` JSON Profile；`PageFilter` 增加 general 分支；`Glossary`/`TextProtector` 接入翻译器；`--profile/--profile-override/--glossary`。
- 阶段 3 完成：`extract/` 数字文字层、OCR、逐页路由；`--mode auto|digital|ocr|hybrid`；断点 meta 增加 mode/profile/source/target/glossary hash。
- 阶段 4 完成：`detect/boilerplate.py` 通用页眉页脚/页码/水印判定；网址/邮箱/行内代码/函数调用默认保护；general prompt 强化术语与格式；表格可用 `skip_regions` 按页保护原文。
- 阶段 5 完成：`pdf_translate/textpdf.py` + `--output-mode image|text`（PyMuPDF redaction + `insert_textbox`）。
- 与原始设计的差异：Profile 采用 JSON（支持可选 YAML）；`filters/` 未拆成独立包，通用规则在 `page_filter.py` + `detect/boilerplate.py`，comic 规则保持原实现；跨页 boilerplate 统计暂未启用，按页位置/正则过滤已满足验收。

---

## 1. 范围与目标

### 本期目标（必须做）

- 源语言：中文、日文、英文，支持手动指定或自动识别。
- 目标语言：简体中文（`zh-CN`）。
- PDF 类型：
  - **数字 PDF**：优先用 PyMuPDF 读取文字层，位置/字号/颜色来自 PDF。
  - **扫描 PDF**：回退现有 Tesseract OCR 路径。
  - 逐页自动选择，也允许强制模式。
- 行业：先做 **通用 Profile + 术语表**，其他行业后续通过 YAML 扩展，不改代码。
- 输出：默认仍是「渲染成图 → 原位擦除 → 绘制中文 → 合成 PDF」，保证版式一致。
- 兼容：现有日文教程的 comic/插画过滤能力保留为 `comic` profile。

### 本期不做（预留扩展）

- 除中文外的目标语言（但接口按多语言设计）。
- RTL（阿拉伯/希伯来）与复杂脚本（印地/泰）的渲染整形。
- 表格结构识别、公式识别、手写识别。
- 利用 LLM 做版面理解/自动分栏。

---

## 2. 现状评估：耦合点清单

| 位置 | 现状 | 问题 |
|---|---|---|
| `translator.py:105,210,347` | `src="ja"`、`dst="zh-CN"`、有道固定 `from=ja, to=zh-CHS` | 语言写死 |
| `translator.py:224-233` | prompt 写死「翻译成中文」语义 | 无法注入行业角色/术语 |
| `translator.py:356-406` | 带上下文 prompt 与普通 prompt 重复三份 | 难统一加术语表/Profile |
| `ocr_engine.py:89` | 默认 `lang="jpn+chi_sim"` | 只适合中日 |
| `page_filter.py:7` | `CJK_RE` 固定中日 Unicode 段 | 英文页会被误判 |
| `page_filter.py` 全文 | 插画/气泡/UI/目录/水印规则 | 只适合绘画教程 |
| `config.py` | `*_MANUAL`、`WATERMARK_BAND_PAGES`、字体候选 | 单本书的坐标/水印写进全局配置 |
| `pipeline.py:288` | 低分修复只认 CJK | 英文低分行不修复 |
| `pipeline.py:373` | `--lang` 默认 `jpn+chi_sim` | 无源语言选择 |
| `renderer.py` | 只考虑 CJK 字体、无文字层 | 无法做可选中 PDF（本期不要求） |
| `requirements.txt` | 有 `pymupdf` 但未使用；OCR 实际靠系统 tesseract | 依赖与实现不一致，数字路径缺失 |

### 关键结论

1. 先把 **语言、行业、提取方式** 三个维度从代码中拆出来。
2. 数字 PDF 是「所有行业」的关键：不要再对所有 PDF 先渲染成图再 OCR。
3. 现有过滤启发式不能作为全局默认，只能作为 `comic` profile 的规则。

---

## 3. 目标架构

```
pdffanyi/
├── config.py                     # 运行时默认值 + 路径 + 向后兼容
├── profiles/
│   ├── general.yaml              # 通用文档（默认）
│   ├── comic.yaml                # 漫画/插画（承接现有规则）
│   └── README.md                 # Profile 字段说明
├── languages/
│   ├── registry.py               # LanguageRegistry / LanguageSpec
│   └── data.py                   # zh/ja/en 三条注册数据（可换 YAML）
├── glossary/
│   ├── loader.py                 # CSV/YAML 术语表加载、匹配、占位保护
│   └── example_general.csv       # 示例
├── extract/
│   ├── base.py                   # Extractor 协议、PageContent、TextLine 统一模型
│   ├── digital.py                # PyMuPDF 文字层提取
│   ├── ocr.py                    # Tesseract 提取（包装现有 OCR）
│   └── router.py                 # auto/digital/ocr/hybrid 逐页路由
├── detect/
│   ├── language.py               # 脚本/语言识别
│   └── boilerplate.py            # 页眉页脚/页码/水印重复检测
├── pdf_translate/
│   ├── pipeline.py               # 编排：extract → detect → filter → translate → render
│   ├── layout.py                 # 保留，输入改为统一 TextLine
│   ├── page_filter.py            # 改为规则引擎，规则由 Profile 装配
│   ├── filters/                  # 拆分现有规则
│   │   ├── base.py               # FilterRule 协议
│   │   ├── boilerplate.py        # 页眉页脚/页码/水印
│   │   ├── comic.py              # 插画区/气泡/UI/目录/艺术字
│   │   └── confidence.py         # 置信度/垃圾框
│   ├── translator.py             # 语言参数化 + 术语表 + Profile prompt
│   ├── renderer.py               # 字体按目标语言选择；保留现有绘制
│   └── pdfwriter.py              # 不变
├── tests/
│   ├── fixtures/
│   └── test_*.py
└── ARCHITECTURE.md / REFACTOR_PLAN.md
```

---

## 4. 核心抽象与接口

### 4.1 语言注册表

```python
# languages/registry.py
@dataclass(frozen=True)
class LanguageSpec:
    code: str                 # "zh" / "ja" / "en"
    name: str                 # "简体中文"
    script: str               # "han" / "kana" / "latin"
    compact: bool             # 是否逐字断行（CJK=True）
    vertical: bool            # 是否支持竖排
    ocr_lang: str             # tesseract 语言包，如 "chi_sim", "jpn", "eng"
    google_code: str          # "zh-CN" / "ja" / "en"
    youdao_code: str | None   # 有道代码，不支持则 None
    llm_name: str             # 提示词里使用的语言名
    font_candidates: list[str]

class LanguageRegistry:
    def get(self, code: str) -> LanguageSpec: ...
    def detect(self, text: str) -> str: ...       # 脚本优先，必要时接 lingua
    def resolve_source(self, value: str, texts: list[str]) -> str:
        """value="auto" 时按 texts 检测；否则校验代码。"""
    def ocr_pack(self, source: str, target: str = "zh") -> str: ...
```

- 首期数据：`zh`、`ja`、`en`，目标固定 `zh`。
- `detect` 规则：
  - 含平假名/片假名 → `ja`
  - 只含汉字 → `zh`
  - 拉丁字母占比高 → `en`
  - 其它 → 回退用户指定或 `en`
- OCR 包：
  - `auto` → `jpn+chi_sim+eng`
  - `ja` → `jpn+eng`
  - `zh` → `chi_sim+eng`
  - `en` → `eng`

### 4.2 统一文本模型

```python
# extract/base.py
@dataclass
class TextLine:
    text: str
    bbox: tuple[float, float, float, float]   # 像素坐标（页面渲染坐标）
    source: str                               # "digital" | "ocr"
    lang: str = ""                            # 检测/指定的源语言
    vertical: bool = False
    score: float = 100.0
    font_size: float | None = None            # digital 路径用
    color: tuple[int, int, int] | None = None # digital 路径用
    spans: list["TextSpan"] = field(default_factory=list)
    meta: dict = field(default_factory=dict)  # 原始 block/line 信息

@dataclass
class PageContent:
    page_no: int
    width_px: int
    height_px: int
    dpi: int
    image: Image.Image | None                 # 渲染图（渲染阶段使用）
    lines: list[TextLine]
    source: str                               # 本页命中的提取方式
```

> 现有 `OCRRegion`/`TextLine` 保留兼容层：`OCRRegion -> TextLine` 适配函数，避免一次性重写全部逻辑。

### 4.3 提取器协议

```python
# extract/base.py
class Extractor(Protocol):
    def extract(self, pdf_path: str, page_no: int, dpi: int) -> PageContent: ...

# extract/digital.py
class DigitalExtractor:
    """PyMuPDF page.get_text("dict") -> TextLine[]
    坐标换算：bbox_pt * dpi / 72。
    行：优先用 PyMuPDF 的 line；跨 span 合并文本。
    竖排：若页面/列高远大于宽，标记 vertical。
    """

# extract/ocr.py
class OCRExtractor:
    """包装现有 TesseractOCR + group_lines。
    输入语言包由 LanguageRegistry 决定。
    """

# extract/router.py
class ExtractionRouter:
    """auto: 数字文字层字符数 >= min_chars 且非乱码 -> digital，否则 ocr。
    digital: 强制数字；ocr: 强制 OCR；hybrid: 数字 + 对图片区补 OCR（后续阶段）。
    """
```

**逐页选择规则（首期）**

- `digital`：`page.get_text("text")` 有效字符数 ≥ 30，且 CJK/拉丁占比合理。
- 否则 `ocr`。
- `--mode auto`（默认）；`--mode digital` / `--mode ocr` 可覆盖。
- 记录每页实际来源到日志与 checkpoint meta，便于排查。

### 4.4 Profile

```python
# profiles 加载
@dataclass
class Profile:
    name: str
    source_languages: list[str]        # ["zh", "ja", "en"]；["auto"] 也行
    target_language: str               # "zh"
    extraction: str                    # "auto" | "digital" | "ocr" | "hybrid"
    filters: list[str]                 # ["boilerplate", "confidence"] 或 comic 规则
    translate_tables: bool
    translate_headers_footers: bool
    translate_watermarks: bool
    translate_ui: bool
    prompt_role: str                   # 行业角色
    prompt_extra: str                  # 额外约束
    glossary: str | None               # 术语表路径
    font_candidates: list[str]
    min_font_size: int
    max_font_size: int
    manual_regions: dict               # 保留给单本书覆盖，不放全局
```

`profiles/general.yaml` 示例：

```yaml
name: general
source_languages: [auto]
target_language: zh
extraction: auto
filters: [confidence, boilerplate]
translate_tables: true
translate_headers_footers: false
translate_watermarks: false
translate_ui: true
prompt_role: "你是专业翻译，忠实、准确、保留数字、单位、专有名词。"
prompt_extra: "保持原文段落结构；不要解释、不要总结、不要添加内容。"
glossary: glossary/example_general.csv
font_candidates:
  - /system/fonts/NotoSansCJK-Regular.ttc
  - /system/fonts/NotoSansSC-Regular.otf
min_font_size: 8
max_font_size: 96
manual_regions: {}
```

`profiles/comic.yaml`：把现有 `ART_REGION_*`、`DIALOGUE_*`、`UI_LABEL_TRANSLATE`、
`TOC_FORCE_REGIONS_MANUAL`、`SKIP_REGIONS_MANUAL`、`WATERMARK_*` 全部迁入，
默认 `source_languages: [ja]`、`translate_ui: false`。

> 单本书的页码坐标不应放进通用 profile，而是放到 `profiles/overrides/<book>.yaml`，
> 由 `--profile-override` 指定；现有坐标原样迁移为 comic 的 override 示例。

### 4.5 术语表

```csv
source,target,case_sensitive,note
CPU,中央处理器,false,硬件
Transformer,变换器,false,机器学习
```

```python
# glossary/loader.py
class Glossary:
    def __init__(self, entries): ...
    @classmethod
    def load(cls, path: str | None) -> "Glossary": ...
    def protect(self, text: str) -> tuple[str, dict[str, str]]:
        """长词优先、大小写可选，替换为 ⟦T0⟧ 占位符。"""
    def restore(self, text: str, mapping: dict[str, str]) -> str: ...
    def prompt_block(self, limit: int = 80) -> str:
        """把命中的术语整理成提示词片段。"""
```

应用策略：

- **免费引擎**（google/youdao）：翻译前占位保护，译文后还原，保证术语不被乱翻。
- **LLM/OpenCode**：同时做占位保护 + prompt 注入术语，双保险。
- 术语表只作用于命中的行，避免 prompt 过长。
- 还原失败（模型改坏占位符）时降级为原文术语并记录日志。

### 4.6 过滤器规则化

```python
# pdf_translate/filters/base.py
class FilterRule(Protocol):
    name: str
    def apply(self, page: PageContent, lines: list[TextLine], ctx: FilterContext) -> list[TextLine]: ...
```

- `confidence`：低置信度、过小框、垃圾宽框、纯符号/重复串。
- `boilerplate`：页眉页脚、页码、重复出现的水印（跨页统计 + 阈值），不再依赖固定坐标。
- `comic`：现有插画区/气泡/UI/目录/艺术字规则，整体搬到 `filters/comic.py`。
- `PageFilter` 保留为兼容门面：按 Profile 的 `filters` 列表装配规则，按顺序执行。
- `PageDecision` 保留字段，另加 `kept`/`dropped` 原因统计，方便调参。

### 4.7 翻译器改造

```python
class Translator:
    def __init__(self, ..., source="auto", target="zh", profile=None, glossary=None): ...
    def translate_lines(self, lines: list[str], source: str | None = None) -> list[str]: ...
    def _system_prompt(self, src_spec, dst_spec, batch_context: str = "") -> str: ...
```

- 所有 `src="ja"`/`dst="zh-CN"` 改为实例字段，按 `LanguageSpec` 映射到各引擎代码。
- 有道：`youdao_code` 为 `None` 的源语言跳过该引擎；或统一传 `auto`（需实测）。
- 统一 prompt 生成：角色（Profile）+ 语言对 + 术语块 + 逐行编号约束 + 上下文。
- `_translate_text` 的 `else` 分支改为显式表驱动，未知引擎报错。
- 新增 `capabilities`：每个引擎支持的语言/是否支持上下文/批量上限，路由时跳过不支持组合。
- 逐行语言可能不同（中英混排）：`translate_lines` 接收 `source` 列表或按行检测；
  首期按页/块检测，混合行用 `auto`。

### 4.8 Pipeline 改造

```python
class Pipeline:
    def __init__(self, profile: Profile, config, extractor=None, translator=None): ...

    def run(self, pdf_path, output_path, pages=None, dpi=None,
            mode=None, debug=False, fresh=False, workdir=None): ...

    def _process_page(self, page_no) -> PageContent:
        content = self.router.extract(...)       # digital / ocr
        self._detect_languages(content)           # 逐行/逐块
        content.lines = self.page_filter.apply(content)
        return content

    def _translate_page(self, content) -> list[str]: ...
    def _render_page(self, content, translated) -> Image: ...
```

- 渲染阶段统一 `PageContent.image`：数字路径也要渲染 PNG（供擦除重绘），但**不 OCR**。
- 低分修复 `_rescue_low_conf` 移到 `OCRExtractor`，接受任意 `script_regex`。
- 断点 `meta.json` 增加：`mode/profile/source/target/glossary_hash/extractor_version`；
  任一变化则丢弃旧断点，避免新旧产物混用。
- 日志增加每页 `extract=digital|ocr`、`lang=`、`kept/dropped` 原因。

### 4.9 渲染器

- `FontManager` 改为按 `LanguageSpec.font_candidates` 选择；目标中文时仍选 CJK 字体。
- `draw_*` 支持 `text_height`、颜色来自 `TextLine.color`（数字路径可用原文字色）。
- 竖排仅在目标语言 `compact/vertical` 且原行 `vertical=True` 时启用；英文源→中文目标通常横排。
- 数字路径可选使用原文字号和颜色，提升还原度。

### 4.10 CLI

```bash
# 通用文档，自动语言
python3 -m pdf_translate.pipeline 输入.pdf --profile general --source auto --target zh

# 英文学术 PDF
python3 -m pdf_translate.pipeline paper.pdf --profile general --source en --glossary terms.csv

# 漫画/插画，沿用现有行为
python3 -m pdf_translate.pipeline book.pdf --profile comic --source ja --mode ocr

# 强制数字/扫描
python3 -m pdf_translate.pipeline doc.pdf --mode digital
python3 -m pdf_translate.pipeline scan.pdf --mode ocr --lang eng
```

新增参数：`--profile`、`--profile-override`、`--source`、`--target`、`--mode`、`--glossary`。
旧参数 `--lang`、`--engine` 等保留；`--lang` 继续作为 OCR 语言包覆盖，未传则由语言注册表推导。

---

## 5. 文件级改造清单

### 新增

| 文件 | 内容 |
|---|---|
| `languages/registry.py` | `LanguageSpec`、`LanguageRegistry`、脚本检测 |
| `languages/data.py`（或 `languages/*.yaml`） | zh/ja/en 注册数据 |
| `profiles/general.yaml`、`profiles/comic.yaml` | 行业配置 |
| `profiles/__init__.py` / `profiles/loader.py` | YAML 加载、校验、默认值、override 合并 |
| `glossary/loader.py` | 术语表加载/匹配/占位/还原 |
| `glossary/example_general.csv` | 示例术语 |
| `extract/base.py` | `TextSpan`、`TextLine`、`PageContent`、`Extractor` |
| `extract/digital.py` | PyMuPDF 文字层提取 |
| `extract/ocr.py` | 包装 Tesseract，含低分修复 |
| `extract/router.py` | 逐页自动选择 |
| `detect/language.py` | 行/页语言判定 |
| `detect/boilerplate.py` | 跨页页眉页脚/水印统计 |
| `pdf_translate/filters/base.py` | `FilterRule`/`FilterContext` |
| `pdf_translate/filters/boilerplate.py` | 通用页眉页脚/页码/水印 |
| `pdf_translate/filters/comic.py` | 现有绘画教程规则迁移 |
| `pdf_translate/filters/confidence.py` | 置信度/垃圾行规则 |
| `tests/fixtures/*.pdf` | 数字/扫描/中英日样例（gitignore 需调整） |
| `tests/test_language.py` 等 | 见测试计划 |

### 修改

| 文件 | 改动 |
|---|---|
| `config.py` | 保留运行时默认值；把书页坐标/水印/艺术区阈值迁到 comic profile；新增 profile/语言默认 |
| `pdf_translate/pipeline.py` | 接入 Profile、Extractor、语言检测、新 checkpoint 字段；CLI 新参数 |
| `pdf_translate/translator.py` | 语言参数化、统一 prompt、术语表、引擎能力表、显式分派 |
| `pdf_translate/page_filter.py` | 改为按 Profile 装配规则的门面，旧逻辑移入 `filters/comic.py` |
| `pdf_translate/ocr_engine.py` | 保留 `OCRRegion`；新增到 `TextLine` 适配；语言包不再写死 |
| `pdf_translate/layout.py` | 支持统一 `TextLine`；断行按 `compact` 属性 |
| `pdf_translate/renderer.py` | 字体按语言、颜色/字号来自 TextLine、兼容旧接口 |
| `pdf_translate/__init__.py` | 导出新类型 |
| `requirements.txt` | 明确 `pymupdf` 用途；OCR 依赖改为可选说明；如需语言检测加 `lingua-language-detector`（可选） |
| `.gitignore` | 允许测试 fixtures，忽略生成的输出/断点 |

### 保持不变

- `pdf_translate/pdfwriter.py`（图片合成 PDF）
- 现有断点目录命名与 `p000N.jpg` 机制（只加 meta 字段）
- google/youdao/llm/opencode 四种引擎本身

---

## 6. 分阶段实施计划

### 阶段 0：基线保护（0.5 天）

- 运行现有测试，记录当前 comic PDF 的页数、OCR 框数、保留行数作为基线。
- 给 `make_pdf`、`group_lines`、`_parse_batch`、`Translator` 语言参数补最小单测。
- **验收**：`pytest` 全绿；能用现有命令生成一份基准输出。

### 阶段 1：语言注册表与去日文化（1–2 天）

- 新增 `languages/`，把 `ja/zh/en` 的 OCR 代码、翻译代码、字体、脚本数据集中。
- `translator.py` 所有语言参数改为实例字段；补齐 prompt 统一函数。
- `ocr_engine.py` 默认语言包由注册表推导；`pipeline --lang` 仍可覆盖。
- `pipeline._rescue_low_conf` 的 CJK 正则改为按源语言脚本。
- `--source auto|zh|ja|en`、`--target zh` 接入。
- **验收**：
  - 同一份英文 PDF 指定 `--source en` 可翻译。
  - 同一份日文 PDF 行为与阶段 0 基线一致。
  - 自动识别中/日/英测试样例正确率 ≥ 95%（简单文本）。

### 阶段 2：Profile 与术语表（2–3 天）

- 新增 `profiles/` 加载与校验，`general`/`comic` 两个 profile。
- 把 `config.py` 中 all 书页专用规则迁到 `profiles/comic.yaml` + override。
- `PageFilter` 改为规则装配器；`filters/` 拆分。
- 新增 `Glossary`，接入 `Translator`（占位保护 + prompt 注入）。
- CLI `--profile/--profile-override/--glossary`。
- **验收**：
  - `--profile general` 不再过滤插画/对话/UI，只做通用清理。
  - `--profile comic` 输出与阶段 0 基线基本一致（保留行数差异可解释）。
  - 术语表中的术语在免费引擎与 LLM 引擎下都按指定译法输出。

### 阶段 3：数字 PDF 双路径（3–4 天）

- 新增 `extract/base.py`、`digital.py`、`ocr.py`、`router.py`。
- 数字路径：PyMuPDF 抽取 `block/line/span`，坐标按 DPI 换算；保留字号与颜色。
- `Pipeline` 改为 `PageContent` 驱动；渲染阶段统一渲染 PNG。
- `--mode auto|digital|ocr|hybrid`；auto 逐页判定。
- 断点 meta 增加 `mode`、`profile`、`extract_version` 等；参数变化自动失效。
- **验收**：
  - 数字 PDF 的 OCR 日志消失，`extract=digital`，速度显著提升。
  - 扫描 PDF 自动走 `extract=ocr`，行为不变。
  - 同一页数字与 OCR 两条路径都能产出 PDF；数字路径原文位置偏移 ≤ 2px（216dpi）。

### 阶段 4：通用文档质量（2–3 天）

- `detect/boilerplate.py` 跨页统计页眉/页脚/页码/重复水印，`general` 默认跳过。
- 表格区域：先做「保护不翻译」策略（无法可靠重绘表格时保留原文），Profile 可配。
- 代码块/网址/邮箱/数字单位保护规则（占位符）。
- `general` profile 的 prompt 强调术语一致性、保留格式。
- **验收**：
  - 多页文档页眉页脚不重复翻译。
  - 网址/邮箱/代码行不被破坏。
  - 术语表 + 保护规则在 LLM 与免费引擎下均生效。

### 阶段 5：可选可选中文字 PDF（后续）

- 用 PyMuPDF redaction 删除原文，`insert_textbox` 写入译文并嵌入字体。
- 与图片覆盖路径并存，`--output-mode image|text`。
- 需要处理字体子集、竖排、字体缺失，风险较高，单独立项。

---

## 7. 测试计划

| 测试 | 内容 |
|---|---|
| `test_language.py` | 中日英检测；代码映射；OCR 包推导 |
| `test_profile.py` | YAML 加载/默认值/override 合并/非法字段报错 |
| `test_glossary.py` | 长词优先、大小写、占位/还原、未命中不注入 |
| `test_extract_digital.py` | PyMuPDF 提取行数/坐标/字号/竖排标记；坐标换算 |
| `test_extract_router.py` | 数字页走 digital、扫描页走 ocr、强制模式 |
| `test_translator_lang.py` | 语言代码传给 google/youdao/llm；不支持组合跳过 |
| `test_filter_general.py` | 通用 profile 不过滤正文；页眉页脚/页码被过滤 |
| `test_filter_comic.py` | 现有规则回归（可复用旧逻辑做对照） |
| `test_pipeline_checkpoint.py` | profile/mode/glossary 变化使断点失效 |
| 回归测试 | 一份日文 comic + 一份英文数字 PDF + 一份中文扫描 PDF，检查页数/关键行/输出文件 |

测试数据放 `tests/fixtures/`，小体积、无版权问题；`.gitignore` 放行 fixtures。

---

## 8. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| PyMuPDF 文字层顺序/坐标与视觉不一致 | 覆盖位置错 | 先用 line bbox，必要时按 span 合并；216dpi 下允许 ±2px；保留 `--mode ocr` 兜底 |
| 中日英混排导致语言检测错误 | 翻错语言 | 逐行检测；提供 `--source` 强制；OCR 用组合包 |
| 通用 profile 过滤太弱，噪声进入翻译 | 成本/质量下降 | `confidence` + `boilerplate` 保底；Profile 可加自定义正则 |
| 通用 profile 过滤太强，漏翻正文 | 内容缺失 | 默认只过滤高频 boilerplate；规则可关闭；日志输出 dropped 原因 |
| comic 规则迁移导致回归 | 现有书输出变化 | 阶段 0 基线 + 对照测试；坐标放 override，不硬编码 |
| 免费引擎语言/术语支持有限 | 术语不一致 | 占位保护 + LLM 优先；引擎能力表跳过不支持语言 |
| 断点与新参数混用 | 输出错页 | meta 记录 mode/profile/source/target/glossary hash，变化即失效 |
| 字体缺失 | 中文乱码 | 启动时校验字体并给出明确错误；字体列表进 Profile |

---

## 9. 依赖与运行环境

- 保留：`pillow`、`requests`、`numpy`、`openai`。
- 明确使用：`pymupdf`（数字 PDF 文字层提取，后续可做可选中输出）。
- OCR：系统 `tesseract` + 语言包 `eng/jpn/chi_sim`；`poppler` 仅 OCR/渲染路径需要。
- 可选：`lingua-language-detector`（更稳的语言检测，中英日短文本可不用）。
- YAML：优先用 `PyYAML`；若不想加依赖，Profile 可先用 JSON，但建议 `pyyaml`。
- 字体：目标中文需要 Noto Sans CJK / Noto Sans SC；Profile 中可配。

---

## 10. 验收标准（整体）

1. `--profile general --source auto` 能翻译英文/日文/中文数字 PDF，并自动选择文字层提取。
2. 扫描 PDF 自动回退 OCR，输出效果不低于当前版本。
3. `--profile comic` 对现有日文教程的翻译结果与当前基线一致（差异可解释）。
4. 术语表中的词在所有引擎下按指定译法输出。
5. 页眉页脚/页码/重复水印在通用 profile 下不被翻译。
6. 断点续传在参数变化时正确失效，不会混用旧页。
7. `pytest` 全绿；新增模块有单元测试；关键路径有回归样例。

---

## 11. 建议的第一步

先做**阶段 1**（语言注册表 + 去日文化 + CLI 的 `--source/--target`），它风险最低、立刻让项目摆脱“只会日译中”；然后再做阶段 2（Profile/术语表），最后接数字 PDF。

如果认可这个方案，我可以从阶段 1 开始提交代码改动。
