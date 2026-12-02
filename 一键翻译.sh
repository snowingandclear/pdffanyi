#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

INPUT=""
OUTPUT=""
ENGINE="youdao"
SOURCE="auto"
PROFILE="general"
ILLUSTRATIONS="auto"
START=""
END=""
FRESH=0
ASSUME_YES=0
ENGINE_SET=0
SOURCE_SET=0
PROFILE_SET=0
ILLUSTRATIONS_SET=0
EXTRA=()
export YOUDAO_GAP="${YOUDAO_GAP:-7}"

usage() {
    printf '%s\n' \
        "用法: ./一键翻译.sh [PDF] [选项]" \
        "" \
        "选项:" \
        "  -o, --output PATH          输出 PDF 路径" \
        "  --engine NAME              google/youdao/llm/opencode (默认 youdao)" \
        "  --source LANG              auto/zh/ja/en (默认 auto)" \
        "  --profile NAME             general/comic (默认 general)" \
        "  --illustrations MODE       auto/translate/skip (默认 auto)" \
        "  --start N                  起始页" \
        "  --end N                    结束页" \
        "  --fresh                    忽略断点重新翻译" \
        "  -y, --yes                  不进入高级设置" \
        "  -h, --help                 显示帮助" \
        "" \
        "也可以直接运行 ./一键翻译.sh，然后从列表选择 PDF。"
}

clean_path() {
    local p="$1"
    p="${p//$'\r'/}"
    p="${p#\"}"
    p="${p%\"}"
    p="${p#\'}"
    p="${p%\'}"
    p="${p/#\~/$HOME}"
    printf '%s' "$p"
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        -o|--output)
            OUTPUT="${2:?缺少 $1 的参数}"
            shift 2
            ;;
        --engine)
            ENGINE="${2:?缺少 --engine 的参数}"
            ENGINE_SET=1
            shift 2
            ;;
        --source)
            SOURCE="${2:?缺少 --source 的参数}"
            SOURCE_SET=1
            shift 2
            ;;
        --profile)
            PROFILE="${2:?缺少 --profile 的参数}"
            PROFILE_SET=1
            shift 2
            ;;
        --illustrations)
            ILLUSTRATIONS="${2:?缺少 --illustrations 的参数}"
            ILLUSTRATIONS_SET=1
            shift 2
            ;;
        --start)
            START="${2:?缺少 --start 的参数}"
            shift 2
            ;;
        --end)
            END="${2:?缺少 --end 的参数}"
            shift 2
            ;;
        --fresh)
            FRESH=1
            shift
            ;;
        -y|--yes)
            ASSUME_YES=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --dpi|--output-mode|--mode|--lang|--glossary|--profile-override|--api-key|--base-url|--model|--fallback|--opencode-url)
            EXTRA+=("$1" "${2:?缺少 $1 的参数}")
            shift 2
            ;;
        --debug)
            EXTRA+=("--debug")
            shift
            ;;
        --)
            shift
            while [ "$#" -gt 0 ]; do
                EXTRA+=("$1")
                shift
            done
            ;;
        -*)
            printf '未知选项: %s\n' "$1" >&2
            usage >&2
            exit 2
            ;;
        *)
            if [ -z "$INPUT" ]; then
                INPUT="$1"
            else
                EXTRA+=("$1")
            fi
            shift
            ;;
    esac
done

if ! command -v python3 >/dev/null 2>&1; then
    printf '缺少 python3\n' >&2
    exit 1
fi

missing=()
for cmd in pdftoppm tesseract; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        missing+=("$cmd")
    fi
done
if [ "${#missing[@]}" -gt 0 ]; then
    printf '缺少系统依赖: %s\n' "${missing[*]}" >&2
    printf '请先运行: pkg install -y poppler tesseract python-numpy freetype\n' >&2
    exit 1
fi

if ! python3 - <<'PY' >/dev/null 2>&1
import PIL
import numpy
import requests
import fitz
PY
then
    printf '缺少 Python 依赖 (Pillow/numpy/requests/pymupdf)\n' >&2
    printf '请先运行: pip install -i https://pypi.tuna.tsinghua.edu.cn/simple pillow requests numpy pymupdf pyyaml\n' >&2
    exit 1
fi

if [ -z "$INPUT" ]; then
    if [ ! -t 0 ]; then
        printf '没有指定 PDF，且当前不是交互终端。\n' >&2
        usage >&2
        exit 2
    fi
    mapfile -d '' PDFS < <(
        for d in "$HOME/storage/downloads" "$HOME/Download" "/storage/emulated/0/Download" "$DIR"; do
            if [ -d "$d" ]; then
                find "$d" -maxdepth 1 -type f -iname '*.pdf' ! -iname '*_translated.pdf' -print0 2>/dev/null
            fi
        done | sort -z -u
    )
    if [ "${#PDFS[@]}" -gt 0 ]; then
        printf '\n发现的 PDF:\n'
        for i in "${!PDFS[@]}"; do
            printf '%3d) %s\n' "$((i + 1))" "${PDFS[$i]}"
        done
        printf '\n'
        read -r -p '输入编号，或直接粘贴 PDF 路径: ' CHOICE
        if [[ "$CHOICE" =~ ^[0-9]+$ ]] && [ "$CHOICE" -ge 1 ] && [ "$CHOICE" -le "${#PDFS[@]}" ]; then
            INPUT="${PDFS[$((CHOICE - 1))]}"
        else
            INPUT="$CHOICE"
        fi
    else
        read -r -p 'PDF 路径: ' INPUT
    fi
fi

INPUT="$(clean_path "$INPUT")"
if [ ! -f "$INPUT" ]; then
    printf '找不到文件: %s\n' "$INPUT" >&2
    exit 1
fi

if [ -z "$OUTPUT" ]; then
    OUTPUT="${INPUT%.pdf}_translated.pdf"
fi
OUTPUT="$(clean_path "$OUTPUT")"

CK="${OUTPUT}_checkpoints"
META_USED=0
if [ -f "$CK/meta.json" ]; then
    META_LINE="$(python3 - "$CK/meta.json" <<'PYMETA'
import json
import sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        m = json.load(f)
except Exception:
    m = {}
ill = m.get("illustrations")
if ill is True:
    ill = "translate"
elif ill is False:
    ill = "skip"
else:
    ill = ""
print(
    m.get("engine", ""),
    m.get("source", ""),
    m.get("profile", ""),
    ill,
    sep="\t",
)
PYMETA
)"
    IFS=$'\t' read -r M_ENGINE M_SOURCE M_PROFILE M_ILLUSTRATIONS <<< "$META_LINE"
    if [ "$ENGINE_SET" -eq 0 ] && [ -n "$M_ENGINE" ]; then
        ENGINE="$M_ENGINE"
        META_USED=1
    fi
    if [ "$SOURCE_SET" -eq 0 ] && [ -n "$M_SOURCE" ]; then
        SOURCE="$M_SOURCE"
        META_USED=1
    fi
    if [ "$PROFILE_SET" -eq 0 ] && [ -n "$M_PROFILE" ]; then
        PROFILE="$M_PROFILE"
        META_USED=1
    fi
    if [ "$ILLUSTRATIONS_SET" -eq 0 ] && [ -n "$M_ILLUSTRATIONS" ]; then
        ILLUSTRATIONS="$M_ILLUSTRATIONS"
        META_USED=1
    fi
fi

if [ "$ASSUME_YES" -eq 0 ] && [ -t 0 ]; then
    if [ "$META_USED" -eq 1 ]; then
        printf '检测到断点，已沿用旧参数。\n'
    fi
    printf '\n输入文件: %s\n' "$INPUT"
    printf '输出文件: %s\n' "$OUTPUT"
    printf '当前设置: 引擎=%s  源语言=%s  Profile=%s  插图=%s\n' \
        "$ENGINE" "$SOURCE" "$PROFILE" "$ILLUSTRATIONS"
    read -r -p '回车开始，输入 a 修改设置，输入 q 退出: ' ACTION
    case "$ACTION" in
        q|Q)
            exit 0
            ;;
        a|A)
            read -r -p '引擎 [1=youdao 2=google 3=llm 4=opencode] (回车保留): ' V
            case "$V" in
                1) ENGINE="youdao"; ENGINE_SET=1 ;;
                2) ENGINE="google"; ENGINE_SET=1 ;;
                3) ENGINE="llm"; ENGINE_SET=1 ;;
                4) ENGINE="opencode"; ENGINE_SET=1 ;;
                "") ;;
                *) printf '引擎未修改\n' ;;
            esac
            read -r -p '源语言 [1=auto 2=en 3=ja 4=zh] (回车保留): ' V
            case "$V" in
                1) SOURCE="auto"; SOURCE_SET=1 ;;
                2) SOURCE="en"; SOURCE_SET=1 ;;
                3) SOURCE="ja"; SOURCE_SET=1 ;;
                4) SOURCE="zh"; SOURCE_SET=1 ;;
                "") ;;
                *) printf '源语言未修改\n' ;;
            esac
            read -r -p 'Profile [1=general 2=comic] (回车保留): ' V
            case "$V" in
                1) PROFILE="general"; PROFILE_SET=1 ;;
                2) PROFILE="comic"; PROFILE_SET=1 ;;
                "") ;;
                *) printf 'Profile 未修改\n' ;;
            esac
            read -r -p '插图内文字 [1=auto 2=translate 3=skip] (回车保留): ' V
            case "$V" in
                1) ILLUSTRATIONS="auto"; ILLUSTRATIONS_SET=1 ;;
                2) ILLUSTRATIONS="translate"; ILLUSTRATIONS_SET=1 ;;
                3) ILLUSTRATIONS="skip"; ILLUSTRATIONS_SET=1 ;;
                "") ;;
                *) printf '插图设置未修改\n' ;;
            esac
            while :; do
                read -r -p '页码范围 (如 5-20；只填 20 = 前20页，留空=全部): ' V
                V="${V// /}"
                V="${V%页}"
                if [ -z "$V" ]; then
                    break
                elif [[ "$V" =~ ^[0-9]+$ ]]; then
                    START=1
                    END="$V"
                    break
                elif [[ "$V" =~ ^([0-9]+)[-~～—－]([0-9]+)$ ]]; then
                    START="${BASH_REMATCH[1]}"
                    END="${BASH_REMATCH[2]}"
                    break
                else
                    printf '页码格式无效: %s，请输入如 1-20 或 20\n' "$V"
                fi
            done
            read -r -p '忽略旧断点重新翻译？[y/N]: ' V
            case "$V" in
                y|Y) FRESH=1 ;;
                *) FRESH=0 ;;
            esac
            ;;
        "") ;;
        *) printf '已取消\n'; exit 0 ;;
    esac
fi

ARGS=(python3 -m pdf_translate.pipeline "$INPUT" -o "$OUTPUT" --engine "$ENGINE" --source "$SOURCE" --profile "$PROFILE" --illustrations "$ILLUSTRATIONS")
if [ -n "$START" ]; then
    ARGS+=(--start "$START")
fi
if [ -n "$END" ]; then
    ARGS+=(--end "$END")
fi
if [ "$FRESH" -eq 1 ]; then
    ARGS+=(--fresh)
fi
if [ "${#EXTRA[@]}" -gt 0 ]; then
    ARGS+=("${EXTRA[@]}")
fi

LOG="${OUTPUT%.pdf}.log"
printf '\n开始翻译\n'
printf '  %s\n' "${ARGS[*]}"
printf '日志: %s\n\n' "$LOG"

set +e
"${ARGS[@]}" 2>&1 | tee -a "$LOG"
STATUS="${PIPESTATUS[0]}"
set -e

if [ "$STATUS" -ne 0 ]; then
    printf '\n翻译失败，退出码 %s。日志: %s\n' "$STATUS" "$LOG" >&2
    exit "$STATUS"
fi

printf '\n完成: %s\n' "$OUTPUT"
