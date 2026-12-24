"""
Web search for the AI ask panel.

The panel itself talks to an OpenAI-compatible `/chat/completions` endpoint, which
has no server-side web_search tool. So searching is done as a **separate** call to
the OpenAI-compatible `/responses` endpoint with the server-side `web_search` tool,
and the retrieved material is injected into the answering prompt as a cited block.

The answering stream is left untouched: same provider, same parsing, same fallbacks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

from app.config import settings

_MAX_SOURCES = 6
_MAX_SUMMARY_CHARS = 1800

# ---------------------------------------------------------------------------
# Trigger heuristics: when is an external lookup actually needed?
# ---------------------------------------------------------------------------

# Hard external-fact signals -> always search.
_HARD_WEB_HINTS: tuple[str, ...] = (
    "新闻",
    "报道",
    "热点",
    "官宣",
    "发布",
    "上线",
    "涨价",
    "降价",
    "排名",
    "排行",
    "背景",
    "真相",
    "是真的吗",
    "真的假的",
    "真假",
    "属实",
    "辟谣",
    "核实",
    "原文",
    "出处",
    "官网",
    "官方",
    "文档",
    "价格",
    "多少钱",
    "版本",
    "什么时候",
    "何时",
    "是什么梗",
    "什么意思梗",
    "现状",
    "趋势",
    "统计",
    "对比",
    "优缺点",
    "口碑",
    "支持吗",
    "是否支持",
    "哪位",
    "怎么评价",
    "是不是真的",
    "是否属实",
    "来源是",
    "出处是",
    "2024",
    "2025",
    "2026",
)

# Soft recency signals -> search only when the question is not purely linguistic.
_SOFT_RECENCY_HINTS: tuple[str, ...] = (
    "最新",
    "最近",
    "现在",
    "目前",
    "近期",
)

# Pure language-learning signals -> never trigger a lookup on their own.
_LANGUAGE_ONLY_HINTS: tuple[str, ...] = (
    "语法",
    "句型",
    "用法",
    "翻译",
    "译文",
    "词性",
    "助词",
    "动词",
    "名词",
    "形容词",
    "敬语",
    "谦语",
    "语态",
    "时态",
    "读音",
    "假名",
    "罗马音",
    "单词",
    "短语",
    "词组",
    "语气",
    "委婉",
    "口语",
    "搭配",
    "后接",
    "前接",
    "例句",
    "这句",
    "这句话",
    "这句话的",
    "含义",
    "什么意思",
)


@dataclass
class WebSource:
    title: str
    url: str

    def to_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url}


@dataclass
class WebSearchOutcome:
    summary: str = ""
    sources: list[WebSource] = field(default_factory=list)
    used: bool = False
    error: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "used": self.used,
            "summary": self.summary,
            "model": self.model,
            "error": self.error,
            "sources": [s.to_dict() for s in self.sources],
        }


def should_search(question: str, mode: str = "auto") -> bool:
    """
    Decide whether a question needs an external lookup.

    mode: "auto" (heuristic), "on" (always), "off" (never).
    """
    m = (mode or "auto").strip().lower()
    if m == "off":
        return False
    if m == "on":
        return True

    q = (question or "").strip()
    if not q:
        return False

    if any(k in q for k in _HARD_WEB_HINTS):
        return True

    soft = any(k in q for k in _SOFT_RECENCY_HINTS)
    lang = any(k in q for k in _LANGUAGE_ONLY_HINTS)
    if soft and not lang:
        return True
    return False


def parse_responses_payload(payload: dict[str, Any]) -> tuple[str, list[WebSource]]:
    """
    Extract (summary_text, sources) from an OpenAI-compatible Responses payload.

    The server-side web_search tool returns citations as `url_citation` annotations
    attached to the `output_text` content part; markdown links and bare URLs in the
    answer text are used as fallbacks.
    """
    summary = ""
    sources: list[WebSource] = []
    seen: set[str] = set()

    def _add(url: str, title: str) -> None:
        u = (url or "").strip()
        if not u.startswith("http") or u in seen:
            return
        seen.add(u)
        sources.append(WebSource(title=(title or u).strip()[:140], url=u))

    output = payload.get("output")
    summary_parts: list[str] = []
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            contents = item.get("content")
            if not isinstance(contents, list):
                continue
            for content in contents:
                if not isinstance(content, dict):
                    continue
                ctype = str(content.get("type") or "")
                if ctype in ("output_text", "text"):
                    text = str(content.get("text") or "").strip()
                    if text:
                        summary_parts.append(text)
                annotations = content.get("annotations")
                if not isinstance(annotations, list):
                    continue
                for ann in annotations:
                    if not isinstance(ann, dict):
                        continue
                    if str(ann.get("type") or "") == "url_citation":
                        _add(str(ann.get("url") or ""), str(ann.get("title") or ""))

    top_text = payload.get("output_text")
    if not summary and isinstance(top_text, str) and top_text.strip():
        summary = top_text
    if not summary and summary_parts:
        summary = "\n".join(summary_parts)

    if not sources:
        for m in re.finditer(r"\[([^\]\n]{1,160})\]\((https?://[^)\s]+)\)", summary or ""):
            _add(m.group(2), m.group(1))
    if not sources:
        for m in re.finditer(r"https?://[^\s)\]，。]+", summary or ""):
            _add(m.group(0), m.group(0))

    return summary.strip(), sources[:_MAX_SOURCES]


def _build_search_instruction(question: str) -> str:
    return (
        "请联网检索下面的问题，并给出简明的事实性结论（中文作答，最多 6 条要点），"
        "每条要点后附来源链接。只陈述有来源支撑的事实；没有可靠来源的部分要明确说明。\n\n"
        f"问题：{question}"
    )


async def search_web(
    question: str,
    *,
    timeout: Optional[float] = None,
) -> WebSearchOutcome:
    """
    Run one server-side web_search call and return the cited result.

    Never raises: any failure degrades to `used=False` with an error message so the
    answering path can continue offline.
    """
    q = (question or "").strip()
    model = settings.openai_search_model
    if not q:
        return WebSearchOutcome(error="空查询", model=model)

    api_key = settings.openai_api_key.strip()
    if not api_key:
        return WebSearchOutcome(error="未配置 OPENAI_API_KEY", model=model)

    url = f"{settings.openai_base_url.rstrip('/')}/responses"
    payload = {
        "model": model,
        "input": _build_search_instruction(q),
        "tools": [{"type": "web_search"}],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    tmo = timeout if timeout is not None else settings.web_search_timeout

    try:
        async with httpx.AsyncClient(timeout=tmo) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                detail = resp.text[:200]
                return WebSearchOutcome(
                    error=f"检索请求失败 HTTP {resp.status_code}: {detail}",
                    model=model,
                )
            data = resp.json()
    except Exception as exc:
        return WebSearchOutcome(error=f"检索异常：{exc}", model=model)

    if not isinstance(data, dict):
        return WebSearchOutcome(error="检索返回格式异常", model=model)

    base_resp = data.get("base_resp")
    if isinstance(base_resp, dict) and base_resp.get("status_code") not in (None, 0):
        return WebSearchOutcome(
            error=(
                f"API 错误 {base_resp.get('status_code')}: "
                f"{base_resp.get('status_msg', '')}"
            ),
            model=model,
        )
    api_error = data.get("error")
    if api_error:
        return WebSearchOutcome(error=f"API 错误：{str(api_error)[:200]}", model=model)

    summary, sources = parse_responses_payload(data)
    if not summary and not sources:
        return WebSearchOutcome(error="检索未返回可用结果", model=model)

    return WebSearchOutcome(
        summary=summary[:_MAX_SUMMARY_CHARS],
        sources=sources,
        used=True,
        model=model,
    )


def format_search_block(outcome: WebSearchOutcome) -> str:
    """
    Render the retrieved material as a cited block injected into the ask prompt.
    """
    if not outcome.used:
        return ""
    if not outcome.summary.strip() and not outcome.sources:
        return ""

    lines: list[str] = [
        "\n【联网检索结果】以下是从公开网络检索到的资料（仅在与问题相关时使用）：",
    ]
    if outcome.summary.strip():
        lines.append(outcome.summary.strip())
    if outcome.sources:
        lines.append("\n【来源】")
        for idx, src in enumerate(outcome.sources, 1):
            lines.append(f"[{idx}] {src.title} — {src.url}")
    lines.append(
        "\n要求：引用检索到的信息时在对应句末用 [编号] 标注来源；"
        "若检索结果与问题无关或不足以回答，直接说明「没有找到可靠信息」，不要编造。"
    )
    return "\n".join(lines)
