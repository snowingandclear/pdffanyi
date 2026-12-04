import json
import os
import re
import time

import requests

from glossary.loader import Glossary, TextProtector
from languages.registry import LanguageRegistry

GOOGLE_MIRRORS = [
    "https://v2g.borber.top",
    "https://translate.googleapis.com",
]
YOUDAO_URL = "https://aidemo.youdao.com/trans"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
REQUEST_GAP = float(os.environ.get("YOUDAO_GAP", "3.0"))
# LLM 请求间最小间隔, 秒。免费档限流时建议调大 (如 85), 可用
# 环境变量 LLM_REQUEST_GAP 覆盖。
LLM_REQUEST_GAP = float(os.environ.get("LLM_REQUEST_GAP", "1.2"))
# 限流特征串: 触发后按 10/20/40/60s 退避
RATE_LIMIT_MARKERS = ("429", "1302", "rate limit", "速率限制", "限流")
MAX_BATCH_CHARS = 400
MAX_BATCH_LINES = 12

DEFAULT_LLM_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
DEFAULT_LLM_MODEL = "glm-4.7-flash"


class Translator:
    """翻译器类: 支持 Google/Youdao/LLM/OpenCode 四种引擎"""

    def __init__(
        self,
        api_key="",
        base_url="",
        model="",
        engine="google",
        temperature=0.2,
        max_batch_chars=None,
        max_batch_lines=None,
        fallback_engine="",
        opencode_url="",
        opencode_user="",
        opencode_pass="",
        source="auto",
        target="zh",
        glossary=None,
        protect_patterns=None,
        prompt_role="",
        prompt_extra="",
    ):
        """初始化翻译器

        Args:
            api_key: LLM API密钥
            base_url: LLM API地址
            model: LLM模型名称
            engine: 翻译引擎 (google/youdao/llm/opencode)
            temperature: LLM生成温度
            max_batch_chars: 批量翻译最大字符数
            max_batch_lines: 批量翻译最大行数
            fallback_engine: 主引擎失败后的兜底引擎
            opencode_url: opencode serve 地址
            opencode_user: opencode 用户名
            opencode_pass: opencode 密码
            source: 源语言代码 (auto/zh/ja/en)
            target: 目标语言代码 (默认 zh)
            glossary: 术语表路径或 Glossary 对象
            protect_patterns: 需要原样保留的正则列表
            prompt_role: Profile 行业角色提示
            prompt_extra: Profile 额外翻译约束
        """
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA})
        self._last_request = 0.0
        self.engine = engine
        self.languages = LanguageRegistry()
        self.source = self.languages.get(source).code
        self.target = self.languages.get(target).code
        self.prompt_role = prompt_role or ""
        self.prompt_extra = prompt_extra or ""
        if isinstance(glossary, str):
            glossary = Glossary.load(glossary)
        self.protector = TextProtector(glossary, protect_patterns)
        self.max_batch_chars = max_batch_chars or MAX_BATCH_CHARS
        self.max_batch_lines = max_batch_lines or MAX_BATCH_LINES
        # 兜底引擎: 主引擎连续失败后自动切换 (如 llm 失败 -> opencode)
        self.fallback_engine = fallback_engine or os.environ.get(
            "LLM_FALLBACK_ENGINE", ""
        )
        self.opencode_url = (
            opencode_url or os.environ.get("OPENCODE_URL", "http://127.0.0.1:4096")
        ).rstrip("/")
        self.opencode_user = opencode_user or os.environ.get(
            "OPENCODE_USER", "opencode"
        )
        self.opencode_pass = opencode_pass or os.environ.get(
            "OPENCODE_SERVER_PASSWORD", ""
        )
        if engine == "llm":
            self.api_key = api_key or os.environ.get("LLM_API_KEY", "")
            self.base_url = base_url or os.environ.get(
                "LLM_BASE_URL", DEFAULT_LLM_BASE_URL
            )
            self.model = model or os.environ.get(
                "LLM_MODEL", DEFAULT_LLM_MODEL
            )
            self.temperature = temperature
            if max_batch_chars:
                self.max_batch_chars = max_batch_chars
            if max_batch_lines:
                self.max_batch_lines = max_batch_lines
            if not self.api_key:
                print(
                    "[translate] 警告: LLM 引擎未配置 API Key (LLM_API_KEY), "
                    "回退到 google 免费接口"
                )
                self.engine = "google"
                self.max_batch_chars = MAX_BATCH_CHARS
                self.max_batch_lines = MAX_BATCH_LINES

    @staticmethod
    def _is_limited(status):
        """判断是否被限流 (返回 True 表示需要等待重试)"""
        return status in ("103", "411", "429")

    def _source_code(self, source=None):
        """解析本次翻译的源语言代码。"""
        if not source:
            return self.source
        return self.languages.resolve_source(source)

    def _target_code(self, target=None):
        """解析本次翻译的目标语言代码。"""
        return self.languages.get(target or self.target).code

    def _engine_code(self, code, engine):
        """把内部语言代码映射成指定引擎的代码。"""
        mapped = self.languages.engine_code(code, engine)
        if not mapped:
            raise RuntimeError(f"{engine} 引擎不支持源语言 {code}")
        return mapped

    def _extra_prompt(self, texts=None):
        """组合 Profile 提示与命中术语，仅 LLM/OpenCode 使用。"""
        parts = []
        if self.prompt_role:
            parts.append(self.prompt_role)
        if self.prompt_extra:
            parts.append(self.prompt_extra)
        terms = self.protector.prompt_block(texts)
        if terms:
            parts.append(terms)
        return "\n".join(parts)

    def _translate_text(self, text, src=None, dst=None, attempts=4,
                        extra_prompt=""):
        """翻译文本 (通用方法, 支持重试和引擎切换)

        Args:
            text: 待翻译文本
            src: 源语言代码 (auto/zh/ja/en), 默认实例 source
            dst: 目标语言代码, 默认实例 target
            attempts: 最大重试次数

        Returns:
            翻译后的文本, 失败返回空字符串
        """
        src_code = self._source_code(src)
        dst_code = self._target_code(dst)
        src_name = self.languages.name(src_code)
        dst_name = self.languages.name(dst_code)

        # LLM 免费档有账户级速率限制, 需要更长的退避与更多重试次数
        max_attempts = 8 if self.engine == "llm" else attempts
        engine = self.engine
        failed = 0
        for attempt in range(max_attempts):
            self._throttle()
            try:
                if engine == "google":
                    result = self._translate_google(
                        text,
                        self._engine_code(src_code, "google"),
                        self._engine_code(dst_code, "google"),
                    )
                elif engine == "llm":
                    result = self._translate_llm(
                        text, src_name, dst_name, extra_prompt
                    )
                elif engine == "opencode":
                    result = self._translate_opencode(
                        text, src_name, dst_name, extra_prompt
                    )
                elif engine == "youdao":
                    result = self._translate_youdao(
                        text,
                        self._engine_code(src_code, "youdao"),
                        self._engine_code(dst_code, "youdao"),
                    )
                else:
                    raise RuntimeError(f"未知翻译引擎: {engine}")
                if result is not None:
                    return result
            except Exception as e:
                err = str(e)
                failed += 1
                limited = any(m in err for m in RATE_LIMIT_MARKERS)
                if limited and engine == "llm":
                    wait = min(10 * 2 ** min(attempt, 3), 60)
                    print(f"[translate] 限流({err[:60]}), 等待 {wait}s...")
                    time.sleep(wait)
                elif (
                    self.fallback_engine
                    and engine != self.fallback_engine
                    and failed >= 2
                ):
                    print(
                        f"[translate] {engine} 引擎连续失败 ({err[:80]}), "
                        f"切换 {self.fallback_engine} 兜底..."
                    )
                    engine = self.fallback_engine
                    failed = 0
                else:
                    print(f"[translate] retry {attempt + 1}: {err[:80]}")
                    time.sleep(2 ** attempt)
        return ""

    def _throttle(self):
        """请求限流控制: 确保两次请求间隔不低于最小间隔"""
        gap = (
            LLM_REQUEST_GAP
            if self.engine in ("llm", "opencode")
            else REQUEST_GAP
        ) - (time.time() - self._last_request)
        if gap > 0:
            time.sleep(gap)
        self._last_request = time.time()

    def _translate_google(self, text, src, dst):
        """Google 翻译: 通过免费镜像接口翻译

        Args:
            text: 待翻译文本
            src: 源语言代码 (如 'ja')
            dst: 目标语言代码 (如 'zh-CN')

        Returns:
            翻译后的文本
        """
        last_err = None
        for mirror in GOOGLE_MIRRORS:
            try:
                resp = self.session.get(
                    f"{mirror}/translate_a/single",
                    params={
                        "client": "gtx",
                        "sl": src,
                        "tl": dst,
                        "dt": "t",
                        "q": text,
                    },
                    timeout=30,
                )
                resp.raise_for_status()
                data = resp.json()
                if data and isinstance(data[0], list):
                    return "".join(
                        part[0] for part in data[0] if part and part[0]
                    ).strip()
                raise RuntimeError(f"谷歌接口异常: {str(data)[:80]}")
            except Exception as e:
                last_err = e
                print(f"[translate] 镜像 {mirror} 失败: {str(e)[:60]}")
        raise RuntimeError(f"所有谷歌镜像失败: {str(last_err)[:60]}")

    def _translate_youdao(self, text, src="ja", dst="zh-CHS"):
        """有道翻译: 通过有道免费接口翻译"""
        resp = self.session.post(
            YOUDAO_URL,
            data={"q": text, "from": src, "to": dst},
            timeout=30,
        )
        data = resp.json()
        if isinstance(data, dict) and data.get("translation"):
            return data["translation"][0].strip()
        status = data.get("errorCode") if isinstance(data, dict) else ""
        if self._is_limited(status):
            print(f"[translate] 限流({status}), 等待 12s...")
            time.sleep(12)
            return None
        raise RuntimeError(f"有道接口异常: {str(data)[:80]}")

    @staticmethod
    def _llm_system_prompt(src, dst, extra=""):
        """生成 LLM 翻译的系统提示词"""
        prompt = (
            f"你是专业译者, 把用户消息中的{src}翻译成{dst}。"
            '用户消息的每一行都以"数字. "开头(如"0. 原文"), '
            '你必须逐行翻译, 输出时保留每一行的"数字. "前缀和原有行序, '
            "一行对应一行, 不合并、不拆分、不遗漏、不删号, "
            "不输出任何解释或额外内容, 翻译不出来的行原样保留。"
        )
        if extra:
            prompt += "\n" + extra
        return prompt

    def _llm_chat(self, messages):
        """调用 OpenAI 兼容接口；未安装 openai 时退回 requests。"""
        try:
            from openai import OpenAI
        except ImportError:
            return self._llm_chat_http(messages)
        client = OpenAI(api_key=self.api_key, base_url=self.base_url,
                        timeout=60)
        resp = client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
        )
        return resp.choices[0].message.content or ""

    def _llm_chat_http(self, messages):
        """纯 requests 的 OpenAI 兼容调用（无需 openai 依赖）。"""
        url = self.base_url.rstrip("/") + "/chat/completions"
        resp = self.session.post(
            url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "messages": messages,
                "temperature": self.temperature,
            },
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()
        try:
            return data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(f"LLM 响应格式异常: {str(data)[:120]}") from e

    def _translate_llm(self, text, src, dst, extra_prompt=""):
        """LLM 翻译: 通过 OpenAI 兼容 API 翻译"""
        content = self._llm_chat([
            {
                "role": "system",
                "content": self._llm_system_prompt(src, dst, extra_prompt),
            },
            {"role": "user", "content": text},
        ])
        return (content or "").strip()

    def _translate_opencode(self, text, src, dst, extra_prompt=""):
        """OpenCode 翻译: 通过本机 opencode serve 翻译"""
        """通过本机 opencode serve 翻译 (http://127.0.0.1:4096)。"""
        url = self.opencode_url
        auth = (self.opencode_user, self.opencode_pass) if self.opencode_pass else None
        timeout = 180
        # 1. 新建 session
        resp = self.session.post(
            f"{url}/session", json={}, auth=auth, timeout=timeout
        )
        resp.raise_for_status()
        sid = resp.json().get("id")
        if not sid:
            raise RuntimeError(f"opencode 创建 session 失败: {str(resp.json())[:100]}")
        try:
            # 2. 发送消息并等待回复 (system 字段带翻译指令, 模型用 opencode 默认)
            msg = self.session.post(
                f"{url}/session/{sid}/message",
                json={
                    "system": self._llm_system_prompt(
                        src, dst, extra_prompt
                    ),
                    "parts": [{"type": "text", "text": text}],
                },
                auth=auth,
                timeout=timeout,
            )
            msg.raise_for_status()
            data = msg.json()
            parts = data.get("parts") or []
            content = "\n".join(
                p.get("text", "")
                for p in parts
                if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
            ).strip()
            if not content:
                raise RuntimeError(f"opencode 空回复: {str(data)[:120]}")
            return content
        finally:
            try:
                self.session.delete(
                    f"{url}/session/{sid}", auth=auth, timeout=10
                )
            except Exception:
                pass

    def translate_lines(self, lines, source=None):
        """批量翻译多行文本 (自动分批, 保持上下文连贯)

        Args:
            lines: 待翻译的文本列表
            source: 本次源语言 (auto/zh/ja/en), 默认实例 source

        Returns:
            翻译后的文本列表
        """
        if not lines:
            return []
        # 翻译前保护术语/URL/邮箱/代码，翻译后还原
        prepared = []
        mappings = []
        for line in lines:
            protected, mapping = self.protector.prepare(line)
            prepared.append(protected)
            mappings.append(mapping)
        extra_prompt = self._extra_prompt(lines)

        translated = []
        current_batch = []
        current_len = 0
        context = []  # 前几批的译文, 用于 LLM 上下文
        index = 0
        for line in prepared:
            if (current_len + len(line) > self.max_batch_chars
                    or len(current_batch) >= self.max_batch_lines) and current_batch:
                batch_result = self._translate_batch(
                    current_batch, context, source, extra_prompt
                )
                restored = [
                    self.protector.restore(
                        batch_result[j], mappings[index + j]
                    )
                    for j in range(len(batch_result))
                ]
                translated.extend(restored)
                context.extend(restored)
                index += len(batch_result)
                if len(context) > 36:  # 3 批 x 12 行
                    context = context[-36:]
                current_batch = []
                current_len = 0
            current_batch.append(line)
            current_len += len(line)
        if current_batch:
            batch_result = self._translate_batch(
                current_batch, context, source, extra_prompt
            )
            restored = [
                self.protector.restore(
                    batch_result[j], mappings[index + j]
                )
                for j in range(len(batch_result))
            ]
            translated.extend(restored)
        return translated

    def _translate_batch(self, lines, context=None, source=None,
                         extra_prompt=""):
        """翻译一批文本 (带上下文支持)"""
        payload = "\n".join(f"{i}. {text}" for i, text in enumerate(lines))
        try:
            if context and self.engine in ("llm", "opencode"):
                content = self._translate_text_with_context(
                    payload, context, src=source,
                    extra_prompt=extra_prompt,
                )
            else:
                content = self._translate_text(
                    payload, src=source, extra_prompt=extra_prompt
                )
        except Exception as e:
            print(f"[translate] batch failed: {str(e)[:80]}")
            content = ""
        translated = self._parse_batch(content, len(lines))
        missing = [i for i, t in enumerate(translated) if not t]
        if missing:
            print(
                f"[translate] {len(missing)}/{len(lines)} 行批量失败，逐行补译..."
            )
            for i in missing:
                translated[i] = self._translate_text(
                    lines[i], src=source, attempts=3,
                    extra_prompt=extra_prompt,
                )
        return translated

    def _translate_text_with_context(self, text, context, src=None, dst=None,
                                     extra_prompt=""):
        """带上下文的翻译 (仅 LLM/OpenCode 引擎支持)"""
        src_code = self._source_code(src)
        dst_code = self._target_code(dst)
        src_name = self.languages.name(src_code)
        dst_name = self.languages.name(dst_code)
        if self.engine == "llm":
            return self._translate_llm_with_context(
                text, context, src_name, dst_name, extra_prompt
            )
        elif self.engine == "opencode":
            return self._translate_opencode_with_context(
                text, context, src_name, dst_name, extra_prompt
            )
        return self._translate_text(
            text, src=src_code, dst=dst_code, extra_prompt=extra_prompt
        )

    def _translate_llm_with_context(self, text, context, src, dst,
                                    extra_prompt=""):
        """带上下文的 LLM 翻译"""
        context_text = "\n".join(f"[前文] {t}" for t in context[-12:])  # 最近 12 行上下文
        extra = "根据前文上下文保持译文连贯性。"
        if extra_prompt:
            extra += "\n" + extra_prompt
        system_prompt = self._llm_system_prompt(src, dst, extra)
        user_content = f"前文译文:\n{context_text}\n\n待翻译:\n{text}" if context_text else text
        content = self._llm_chat([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ])
        return (content or "").strip()

    def _translate_opencode_with_context(self, text, context, src, dst,
                                         extra_prompt=""):
        """带上下文的 OpenCode 翻译"""
        url = self.opencode_url
        auth = (self.opencode_user, self.opencode_pass) if self.opencode_pass else None
        timeout = 180
        resp = self.session.post(
            f"{url}/session", json={}, auth=auth, timeout=timeout
        )
        resp.raise_for_status()
        sid = resp.json().get("id")
        if not sid:
            raise RuntimeError(f"opencode 创建 session 失败: {str(resp.json())[:100]}")
        try:
            context_text = "\n".join(f"[前文] {t}" for t in context[-12:])
            extra = "根据前文上下文保持译文连贯性。"
            if extra_prompt:
                extra += "\n" + extra_prompt
            system_prompt = self._llm_system_prompt(src, dst, extra)
            user_content = f"前文译文:\n{context_text}\n\n待翻译:\n{text}" if context_text else text
            msg = self.session.post(
                f"{url}/session/{sid}/message",
                json={
                    "system": system_prompt,
                    "parts": [{"type": "text", "text": user_content}],
                },
                auth=auth,
                timeout=timeout,
            )
            msg.raise_for_status()
            data = msg.json()
            parts = data.get("parts") or []
            content = "\n".join(
                p.get("text", "")
                for p in parts
                if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
            ).strip()
            if not content:
                raise RuntimeError(f"opencode 空回复: {str(data)[:120]}")
            return content
        finally:
            try:
                self.session.delete(
                    f"{url}/session/{sid}", auth=auth, timeout=10
                )
            except Exception:
                pass

    @staticmethod
    def _parse_batch(content, expected):
        """解析批量翻译结果 (支持 JSON/编号列表/纯文本格式)"""
        if not content:
            return [""] * expected
        items = {}
        try:
            data = json.loads(content)
            if isinstance(data, list):
                for i, item in enumerate(data):
                    items[i] = str(item).strip()
            elif isinstance(data, dict):
                for key, value in data.items():
                    try:
                        items[int(key)] = str(value).strip()
                    except (ValueError, TypeError):
                        for idx, v in enumerate(value):
                            items[idx] = str(v).strip()
        except json.JSONDecodeError:
            for match in re.finditer(r"^\s*(\d+)[\.:、]\s*(.+)$", content, re.MULTILINE):
                items[int(match.group(1))] = match.group(2).strip()
            if not items:
                parts = [p.strip() for p in content.splitlines() if p.strip()]
                for idx, part in enumerate(parts):
                    items[idx] = part
        return [items.get(i, "").strip() for i in range(expected)]
