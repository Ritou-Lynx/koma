from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.ai import build_ask_context_prompt, router as ai_api_router
from app.api.study import router as study_api_router
from app.schemas import AskAIRequest, Cue, EchoCacheV1
from app.session_store import SessionRecord, SessionStore
from app.study.logger import StudyLogger
from app.web.search import (
    WebSearchOutcome,
    WebSource,
    format_search_block,
    parse_responses_payload,
    should_search,
)


# ---------------------------------------------------------------------------
# 1. Responses payload parsing (server-side web_search citations)
# ---------------------------------------------------------------------------


def _responses_payload() -> dict[str, Any]:
    return {
        "id": "resp_1",
        "status": "completed",
        "model": "MiniMax-M4",
        "output": [
            {"type": "reasoning", "content": [{"type": "reasoning_text", "text": "thinking"}]},
            {"type": "web_search_call"},
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": "M4 是 MiniMax 的旗舰模型。",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "url": "https://www.minimax.cn/blog/m4",
                                "title": "MiniMax M4",
                            },
                            {
                                "type": "url_citation",
                                "url": "https://platform.minimax.cn/docs",
                                "title": "MiniMax 文档",
                            },
                            {
                                "type": "url_citation",
                                "url": "https://www.minimax.cn/blog/m4",
                                "title": "重复链接",
                            },
                        ],
                    }
                ],
            },
        ],
    }


def test_parse_responses_payload_extracts_summary_and_numbered_sources() -> None:
    summary, sources = parse_responses_payload(_responses_payload())
    assert "M4 是 MiniMax 的旗舰模型" in summary
    assert [s.url for s in sources] == [
        "https://www.minimax.cn/blog/m4",
        "https://platform.minimax.cn/docs",
    ]
    assert sources[0].title == "MiniMax M4"


def test_parse_responses_payload_falls_back_to_markdown_links() -> None:
    payload = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": "见 [官方发布](https://example.com/a) 与 [文档](https://example.com/b)",
                    }
                ],
            }
        ]
    }
    summary, sources = parse_responses_payload(payload)
    assert "官方发布" in summary
    assert [s.url for s in sources] == ["https://example.com/a", "https://example.com/b"]
    assert sources[0].title == "官方发布"


def test_parse_responses_payload_joins_all_output_text_parts() -> None:
    payload = {
        "output": [
            {"type": "reasoning", "content": [{"type": "reasoning_text", "text": "先思考"}]},
            {"type": "web_search_call"},
            {
                "type": "message",
                "content": [
                    {"type": "output_text", "text": "我来帮你检索一下。"},
                    {"type": "output_text", "text": "查到了：今天是晴天。"},
                ],
            },
        ]
    }
    summary, sources = parse_responses_payload(payload)
    assert "我来帮你检索一下。" in summary
    assert "查到了：今天是晴天。" in summary
    assert "先思考" not in summary
    assert sources == []


def test_parse_responses_payload_prefers_top_level_output_text() -> None:
    payload = {
        "output_text": "聚合后的最终回答",
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": "分块回答"}],
            }
        ],
    }
    summary, _ = parse_responses_payload(payload)
    assert summary == "聚合后的最终回答"


def test_parse_responses_payload_handles_empty_output() -> None:
    summary, sources = parse_responses_payload({"output": []})
    assert summary == ""
    assert sources == []


# ---------------------------------------------------------------------------
# 2. Trigger heuristic: only look things up when external facts are needed
# ---------------------------------------------------------------------------


def test_should_search_hard_external_signals() -> None:
    assert should_search("这篇报道是真的吗") is True
    assert should_search("MiniMax 最新发布了什么") is True
    assert should_search("这句话的出处是哪家媒体") is True


def test_should_search_ignores_pure_language_questions() -> None:
    assert should_search("这里的语法点怎么理解") is False
    assert should_search("这句台词的读音和敬语对吗") is False
    assert should_search("翻译一下这句") is False
    assert should_search("このニュアンスを教えて") is False


def test_should_search_soft_recency_only_without_language_cue() -> None:
    assert should_search("最近有什么新的语音模型") is True
    # recency + a language-learning cue stays offline
    assert should_search("最近这个词的用法有没有变化") is False


def test_should_search_respects_explicit_mode() -> None:
    assert should_search("随便什么问题", "on") is True
    assert should_search("最近有什么新闻", "off") is False


# ---------------------------------------------------------------------------
# 3. Prompt block injection
# ---------------------------------------------------------------------------


def test_format_search_block_numbers_sources_and_sets_citation_rule() -> None:
    outcome = WebSearchOutcome(
        summary="M4 已发布。",
        sources=[WebSource(title="官方博客", url="https://example.com/a")],
        used=True,
    )
    block = format_search_block(outcome)
    assert "【联网检索结果】" in block
    assert "[1] 官方博客 — https://example.com/a" in block
    assert "不要编造" in block


def test_format_search_block_empty_when_not_used() -> None:
    assert format_search_block(WebSearchOutcome(error="boom")) == ""


# ---------------------------------------------------------------------------
# 4. /api/ai/ask integration: search event + injected block
# ---------------------------------------------------------------------------


def _build_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    temp_store = SessionStore(root_dir=tmp_path)
    temp_logger = StudyLogger(db_path=tmp_path / "study.sqlite")
    monkeypatch.setattr("app.api.ai.session_store", temp_store)
    monkeypatch.setattr("app.api.ai.study_logger", temp_logger)
    monkeypatch.setattr("app.api.study.study_logger", temp_logger)

    cues = [
        Cue(index=i, start_ms=i * 1000, end_ms=(i + 1) * 1000, text=f"第{i}句のセリフです。")
        for i in range(4)
    ]
    rec = SessionRecord(
        session_id="ep01",
        title="テストアニメ",
        episode="EP01",
        language="ja",
        source_kind="local",
        video_path=None,
        subtitle_path=None,
        cache_path=None,
        cache_hit=False,
        enriched=False,
        data=EchoCacheV1(language="ja", cues=cues),
    )
    temp_store.upsert(rec)

    app = FastAPI()
    app.include_router(ai_api_router)
    app.include_router(study_api_router)
    return TestClient(app)


def test_ask_endpoint_search_injects_block_and_emits_search_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _build_client(tmp_path, monkeypatch)

    captured: dict[str, str] = {}

    async def fake_stream_ask(prompt: str, system_prompt: str = "", timeout: float = 60.0):
        captured["prompt"] = prompt
        yield "根据检索结果：", "openai_compat"

    async def fake_search_web(question: str, *, timeout: float | None = None):
        captured["question"] = question
        return WebSearchOutcome(
            summary="2026 年的最新版本是 X。",
            sources=[WebSource(title="来源一", url="https://example.com/a")],
            used=True,
            model="MiniMax-M4",
        )

    monkeypatch.setattr("app.api.ai.ai_router.stream_ask", fake_stream_ask)
    monkeypatch.setattr("app.api.ai.search_web", fake_search_web)

    req = AskAIRequest(
        session_id="ep01",
        language="ja",
        cue_index=1,
        question="这个技术的最新版本是什么",
        web_search="on",
    )
    with client.stream("POST", "/api/ai/ask", json=req.model_dump()) as resp:
        assert resp.status_code == 200
        raw_sse = "".join(resp.iter_text())

    events = [
        json.loads(line[5:].strip())
        for line in raw_sse.splitlines()
        if line.startswith("data:")
    ]
    search_events = [e["search"] for e in events if "search" in e]
    assert search_events[0]["status"] == "running"
    assert search_events[-1]["status"] == "done"
    assert search_events[-1]["sources"][0]["url"] == "https://example.com/a"

    # The retrieved material must reach the answering model
    assert "【联网检索结果】" in captured["prompt"]
    assert "[1] 来源一 — https://example.com/a" in captured["prompt"]
    assert "2026 年的最新版本是 X" in captured["prompt"]


def test_ask_endpoint_skips_search_when_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _build_client(tmp_path, monkeypatch)

    captured: dict[str, str] = {}

    async def fake_stream_ask(prompt: str, system_prompt: str = "", timeout: float = 60.0):
        captured["prompt"] = prompt
        yield "回答", "openai_compat"

    async def fake_search_web(question: str, *, timeout: float | None = None):
        raise AssertionError("search must not run when mode=off")

    monkeypatch.setattr("app.api.ai.ai_router.stream_ask", fake_stream_ask)
    monkeypatch.setattr("app.api.ai.search_web", fake_search_web)

    req = AskAIRequest(
        session_id="ep01",
        language="ja",
        cue_index=1,
        question="这个技术的最新版本是什么",
        web_search="off",
    )
    with client.stream("POST", "/api/ai/ask", json=req.model_dump()) as resp:
        assert resp.status_code == 200
        raw_sse = "".join(resp.iter_text())

    events = [
        json.loads(line[5:].strip())
        for line in raw_sse.splitlines()
        if line.startswith("data:")
    ]
    assert not any("search" in e for e in events)
    assert "【联网检索结果】" not in captured["prompt"]


def test_ask_endpoint_auto_mode_skips_search_for_language_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _build_client(tmp_path, monkeypatch)

    async def fake_stream_ask(prompt: str, system_prompt: str = "", timeout: float = 60.0):
        yield "语法解释", "openai_compat"

    async def fake_search_web(question: str, *, timeout: float | None = None):
        raise AssertionError("auto mode must not search for pure language questions")

    monkeypatch.setattr("app.api.ai.ai_router.stream_ask", fake_stream_ask)
    monkeypatch.setattr("app.api.ai.search_web", fake_search_web)

    req = AskAIRequest(
        session_id="ep01",
        language="ja",
        cue_index=1,
        question="这里的语法点怎么理解",
        web_search="auto",
    )
    with client.stream("POST", "/api/ai/ask", json=req.model_dump()) as resp:
        assert resp.status_code == 200
        raw_sse = "".join(resp.iter_text())

    events = [
        json.loads(line[5:].strip())
        for line in raw_sse.splitlines()
        if line.startswith("data:")
    ]
    assert not any("search" in e for e in events)


def test_build_ask_context_prompt_appends_search_block() -> None:
    req = AskAIRequest(language="ja", cue_index=0, question="问题")
    prompt, _cue, _win = build_ask_context_prompt(req, search_block="【联网检索结果】XYZ")
    assert prompt.endswith("【联网检索结果】XYZ")
    assert "【用户追问】问题" in prompt
