# Profile 配置说明

Profile 描述“这类文档怎么翻译”，通过 `--profile` 选择，`--profile-override` 可对单本文档覆盖。

内置：

- `general.json`：通用文档。只清理页眉/页脚/页码/水印，正文、表格、代码说明全部保留。
- `comic.json`：漫画/插画。承接原有的插画区、对话气泡、UI、目录、水印规则。

## 字段

| 字段 | 说明 |
|---|---|
| `name` | Profile 名称 |
| `source_languages` | 默认源语言列表，第一项生效；`["auto"]` 表示逐页检测 |
| `target_language` | 目标语言，当前默认 `zh` |
| `extraction` | `auto` / `digital` / `ocr` / `hybrid` |
| `filter_mode` | `general` 或 `comic` |
| `filters` | 规则名列表（预留，当前由 `filter_mode` 决定实现） |
| `translate_tables` | 是否翻译表格文字（预留） |
| `translate_headers_footers` | 是否翻译页眉页脚 |
| `translate_watermarks` | 是否翻译水印 |
| `translate_ui` | 是否翻译 UI/截图文字（comic 默认关闭） |
| `translate_illustrations` | 是否翻译插画/图表内文字；general 默认开启，comic 默认关闭 |
| `prompt_role` | 注入 LLM 的行业角色 |
| `prompt_extra` | 注入 LLM 的额外约束 |
| `glossary` | 术语表路径（CSV/JSON） |
| `protect_patterns` | 原样保留的正则列表（URL/邮箱/代码等） |
| `font_candidates` | 中文字体候选路径，空则用 `config.FONT_CANDIDATES` |
| `min_font_size` / `max_font_size` | 渲染字号范围 |
| `manual_regions`、`skip_regions`、`toc_force_regions`、`watermark_bands` | 页级坐标覆盖，键为页码 |
| `filter_options` | 旧过滤代码读取的参数，键名与原 `config.py` 一致 |

## 自定义

```bash
python3 -m pdf_translate.pipeline doc.pdf --profile profiles/my.json
python3 -m pdf_translate.pipeline doc.pdf --profile general \
  --profile-override profiles/my-book.json
```

Override 会与基础 Profile 深度合并，适合放单本书的页级坐标。

## JSON 与 YAML

内置配置用 JSON，无需额外依赖。若安装 `pyyaml`，也可直接加载 `.yaml` / `.yml`。
