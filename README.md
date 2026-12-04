# pdffanyi — 高精度 PDF 翻译工具

基于 pixiv_illust-illustrationCatch-master/others/pdfTranslate 开源原型重构，把中文/日文/英文 PDF 翻译成简体中文。默认保留版式与图片（描图级覆盖重绘），数字 PDF 也可选输出可选中文本。

## 功能特性

### 核心功能
- **数字/扫描/混合三路径**: 数字 PDF 优先读文字层（更快更准），扫描件自动回退 Tesseract OCR；图片正文+零星文字层的混合 PDF 自动对页面内大图补 OCR（hybrid），避免只翻到页眉页脚
- **多语言**: 源语言 `auto/zh/ja/en`，按页自动检测；目标中文
- **行业 Profile**: `general` 通用文档、`comic` 漫画/插画；支持自定义 JSON/YAML 与单书 override
- **术语表**: CSV/JSON 术语保护 + LLM 提示词注入，免费与付费引擎都按指定译法输出
- **智能过滤**: 通用模式只清页眉页脚/页码/水印；漫画模式识别插画区、气泡、UI、目录等
- **多引擎翻译**: 支持 Google/Youdao(免费)、LLM/OpenCode(付费高质量) 四种翻译引擎
- **上下文翻译**: LLM/OpenCode 引擎支持保留最近 36 行译文作为上下文，保持前后文连贯
- **背景擦除重绘**: 智能采样背景色擦除原文，自动检测文字颜色(白字/黑字)，在原位置绘制译文
- **断点续传**: 每完成一页自动保存进度，参数或术语表变化时自动失效旧断点

### 智能特性
- **横竖排自动识别**: 自动检测文字方向，横排/竖排文字分别处理
- **字号自动适配**: 根据原文大小自动调整译文字号，过长文字自动换行或缩字号
- **文字颜色检测**: 数字路径优先使用原文字色，OCR 路径按背景亮度自动选择黑白
- **低置信度修复**: 按源语言字符集裁图放大重识别，中/日/英均可修复
- **格式保护**: URL、邮箱、行内代码、函数调用等默认原样保留
- **兜底机制**: 主引擎连续失败自动切换到备用引擎，确保翻译完成

## 依赖安装

```bash
# 系统依赖 (Termux)
pkg install -y poppler tesseract python-numpy freetype

# tesseract 语言包 (tessdata_best 版, 放至 $PREFIX/share/tessdata/):
#   jpn / jpn_vert / chi_sim / chi_sim_vert
#   来源: https://github.com/tesseract-ocr/tessdata_best

# Python 依赖 (pymupdf 用于数字文字层/可选中输出, pyyaml 可选)
pip install -i https://pypi.tuna.tsinghua.edu.cn/simple pillow openai requests pymupdf pyyaml
```

## 一键启动

```bash
cd /storage/emulated/0/Download/code/pdffanyi
bash 一键翻译.sh
```

不传文件时会列出下载目录中的 PDF；也可以直接传入路径。默认使用 `youdao` 免费引擎、`general` Profile、自动源语言，输出到原文件旁边的 `_translated.pdf`，并写入同名 `.log` 日志。若检测到旧断点，会自动沿用断点里的引擎、源语言、Profile 和插图设置，避免误删进度。

```bash
bash 一键翻译.sh 输入.pdf --illustrations skip
bash 一键翻译.sh 输入.pdf --engine google --source en --start 5 --end 20
```

若已安装 Termux:Widget，已生成桌面快捷方式 `~/.shortcuts/一键翻译.sh`，可在桌面添加后一键运行。Android 共享存储不支持保留可执行位，因此项目内用 `bash 一键翻译.sh` 运行。

## 快速开始

```bash
cd ~/projects/AiSmallTools/pdffanyi

# 交互式运行 (选择引擎和输入key)
python3 -m pdf_translate.pipeline 输入.pdf -o 输出.pdf

# 使用免费 Google 引擎
python3 -m pdf_translate.pipeline 输入.pdf --engine google -o 输出.pdf

# 指定源语言 (auto/zh/ja/en), 目标语言默认 zh
python3 -m pdf_translate.pipeline 英文文档.pdf --source en --target zh -o 输出.pdf

# 使用高质量 LLM 引擎 (需要API key)
python3 -m pdf_translate.pipeline 输入.pdf --engine llm \
  --api-key sk-xxxx --base-url https://api.deepseek.com \
  --model deepseek-v4-flash -o 输出.pdf

# 只翻译指定页码范围
python3 -m pdf_translate.pipeline 输入.pdf --start 1 --end 10

# 调试模式 (保存调试图)
python3 -m pdf_translate.pipeline 输入.pdf --debug
```

## 参数说明

| 参数 | 默认值 | 说明 |
|---|---|---|
| `-o, --output` | `输入名_translated.pdf` | 输出PDF路径 |
| `--start / --end` | 全部页 | 页码范围(从1开始) |
| `--dpi` | 216 | 渲染分辨率, 越高OCR越准但越慢 |
| `--source` | `auto` | 源语言: auto/zh/ja/en, auto 按页自动检测 |
| `--target` | `zh` | 目标语言(当前支持 zh) |
| `--lang` | 按 `--source` 推导 | OCR语言包, 如 auto=`jpn+chi_sim+eng` |
| `--psm` | 11 | tesseract版面模式(11=稀疏文本) |
| `--debug` | 关 | 保存调试图和中间文件 |
| `--fresh` | 关 | 强制重新翻译(忽略断点) |
| `--engine` | `google` | 翻译引擎(google/youdao/llm/opencode) |
| `--api-key` | `.env.local` | LLM API密钥 |
| `--base-url` | `.env.local` | LLM API地址 |
| `--model` | `.env.local` | LLM模型名 |
| `--fallback` | `opencode` | 主引擎失败后的兜底引擎 |
| `--profile` | `general` | 行业/文档配置: general/comic 或自定义 JSON/YAML |
| `--profile-override` | 无 | 单文档 Profile 覆盖文件 |
| `--glossary` | Profile 配置 | 术语表 CSV/JSON |
| `--mode` | Profile 配置 | 提取方式: auto/digital/ocr/hybrid |
| `--output-mode` | `image` | image=图片覆盖, text=数字PDF可选中文本 |
| `--illustrations` | `auto` | 插图内文字: auto=按Profile, translate=翻译, skip=保留原文 |

## 行业配置与术语表

- `profiles/general.json`: 通用文档，只过滤页眉页脚、页码、水印，正文全保留。
- `profiles/comic.json`: 漫画/插画，承接原插画区、对话气泡、UI、目录、水印规则。
- `--glossary terms.csv`: 术语表 `source,target,case_sensitive,note`，翻译前占位保护、翻译后还原，并注入 LLM 提示词。
- `--mode auto`: 有文字层的数字 PDF 直接抽取；文字层很少且页面含大图时自动走 hybrid（图片区 OCR + 图片外数字文字）；扫描件自动回退 OCR。
- `--output-mode text`: 仅适用于有数字文字层的 PDF，输出可选中、可复制的文本（需 pymupdf）。
- Profile 的 `layout_detector` 可选 `none`（默认）/`pdf`/`docling`/`paddle`：启用后 figure/table/caption/formula 内文字不翻译、不重绘；可选后端未安装时自动回退阶段 1。

```bash
# 英文数字 PDF，通用行业，带术语表
python3 -m pdf_translate.pipeline paper.pdf --profile general --source en \
  --glossary glossary/example_general.csv --output-mode text -o paper_zh.pdf

# 日文漫画/插画，沿用原有过滤规则
python3 -m pdf_translate.pipeline book.pdf --profile comic --source ja --mode ocr

# 通用文档中不翻译插图/图表内的文字
python3 -m pdf_translate.pipeline paper.pdf --profile general --illustrations skip
```

## 配置文件

项目根目录 `.env.local`(已gitignore)保存LLM配置:

```bash
LLM_API_KEY=sk-xxxxxxxx
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-v4-flash
LLM_TEMPERATURE=0.2
LLM_REQUEST_GAP=1.2
LLM_FALLBACK_ENGINE=opencode
```

## 翻译引擎对比

| 引擎 | 费用 | 速度 | 质量 | 上下文 |
|---|---|---|---|---|
| Google | 免费 | 快 | 一般 | 不支持 |
| Youdao | 免费 | 快 | 一般 | 不支持 |
| LLM (DeepSeek) | 付费 | 慢 | 最好 | 支持 |
| OpenCode | 免费 | 慢 | 好 | 支持 |

## 工作流程

```
PDF → 渲染图片 → 文字层/OCR → 语言检测 → Profile过滤 → 术语保护 → 翻译
    → 背景擦除/文字层redaction → 绘制或写入译文 → 合成PDF
```

1. **渲染**: 使用 poppler 将 PDF 每页转为 PNG 图片
2. **提取**: 数字页用 PyMuPDF 读文字层，扫描页用 Tesseract OCR
3. **过滤**: `general` 清页眉页脚/页码/水印；`comic` 识别插画区/气泡/UI 等
4. **翻译**: 按页检测源语言，术语表占位保护后交给翻译引擎
5. **擦除**: 图片模式采样背景色覆盖；文本模式用 redaction 删除原文
6. **绘制**: 图片模式在原位置绘制中文；文本模式 `insert_textbox` 写入
7. **合成**: 图片模式合成 PDF；文本模式直接保存原 PDF 的文字层

## 已知限制

- 默认输出为整页图片PDF(不可选中复制文字,体积较大)；数字 PDF 可用 `--output-mode text`
- 花体装饰字/手绘标注类文字OCR识别率低
- 纯图片页无文字框则原样透传
- 免费引擎不支持上下文翻译,一词多义可能翻错
- 可选中文本模式的竖排/复杂版式仍可能溢出，必要时改用图片模式

## 目录结构

```
pdffanyi/
├── config.py                    # 运行时默认配置
├── .env.local                   # AI key(本地,不进git)
├── requirements.txt             # Python依赖
├── ARCHITECTURE.md              # 架构与文件说明
├── REFACTOR_PLAN.md             # 通用化重构方案
├── 使用文档.md                  # 详细使用文档
├── README.md                    # 本文件
├── languages/                   # 语言注册表(zh/ja/en + 检测)
├── profiles/                    # 行业配置(general/comic)
├── glossary/                    # 术语表与受保护文本
├── extract/                     # 提取层(数字PDF/OCR/路由)
├── detect/                      # 语言/页眉页脚/页码检测
├── tests/                       # 测试
└── pdf_translate/
    ├── __init__.py              # 惰性公共 API
    ├── ocr_engine.py            # OCR引擎(Tesseract TSV识别)
    ├── layout.py                # 文本行布局(区域合并/横竖排分组)
    ├── page_filter.py           # 过滤门面(通用/漫画规则)
    ├── translator.py            # 翻译引擎(含语言/术语表/提示词)
    ├── renderer.py              # 渲染器(背景擦除/文字颜色检测/译文绘制)
    ├── pdfwriter.py             # PDF生成(图片合成PDF)
    ├── textpdf.py               # 可选中文本PDF(redaction+insert)
    └── pipeline.py              # 主流程+CLI(断点续传/双路径/行业配置)
```

## 代码注释

所有模块的函数都添加了详细的中文注释,可以在 Acode 等代码编辑器中查看:
- `translator.py`: 翻译器类、各引擎实现、批量翻译、上下文翻译
- `pipeline.py`: PDF翻译主流程、断点续传、OCR修复
- `renderer.py`: 背景色采样、前景擦除、文字颜色检测、字号适配、横竖排绘制
- `ocr_engine.py`: OCR区域、Tesseract引擎、TSV解析、单词合并
- `layout.py`: 文本行合并规则、重叠比例计算、水平间距计算
- `pdfwriter.py`: PDF生成原理

## 许可证

MIT License
