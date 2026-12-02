from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai.calibrator import (
    align_and_validate_phrases,
    apply_diff_to_cue,
    calibrate_cache,
)
from app.ai.router import MultiChannelRouter, _prepare_windows_safe_argv
from app.api.ai import build_ask_context_prompt, router as ai_api_router
from app.api.lookup import router as lookup_api_router
from app.api.study import router as study_api_router
from app.config import settings
from app.nlp.dictionary import lookup_offline
from app.nlp.phrase_heuristics import extract_heuristic_phrases
from app.nlp.tokenizer import (
    analyze_word_in_context,
    hiragana_to_romaji,
     is_hiragana,
    has_kanji,
    katakana_to_hiragana,
    populate_cues_tokens,
    split_kanji_okurigana,
    tokenize_text,
)
from app.schemas import AskAIRequest, Cue, EchoCacheV1, StudyEventRequest
from app.session_store import SessionRecord, SessionStore
from app.study.logger import StudyLogger


# ---------------------------------------------------------------------------
# 1. Japanese & English Tokenizer, Okurigana Stripping & Lossless Reconstruction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "せっかく見つけた夢だから、ここで諦めるわけにはいかない。",
        "言い訳なんか聞きたくない！  本当に大丈夫なの？\n次の駅で待ってるよ。",
        "アルバイトの申し込みは今日までだっけ…？ 100%無理じゃん！",
        "   空白と\tタブと、句読点「」！？！？そのまま残る。  ",
    ],
)
def test_tokenize_japanese_lossless_and_ruby_invariants(text: str) -> None:
    tokens = tokenize_text(text, language="ja")
    # Ironclad invariant 1: 100% lossless concatenation
    assert "".join(t.surface for t in tokens) == text

    for tok in tokens:
        if not has_kanji(tok.surface):
            # Ironclad invariant 2: pure kana, katakana, ASCII, spaces, punctuation have reading == ""
            assert tok.reading == "", f"Non-kanji token {tok!r} had non-empty reading"
        elif tok.reading:
            # Ironclad invariant 3: kanji reading is hiragana (no katakana or kanji)
            assert not has_kanji(tok.reading)
            assert all(is_hiragana(c) or c == "ー" for c in tok.reading), (
                f"Kanji token {tok!r} reading is not pure hiragana"
            )


def test_okurigana_stripping_precision() -> None:
    # Leading/trailing okurigana stripping
    t1 = split_kanji_okurigana("見つけた", "みつけた")
    assert [(t.surface, t.reading) for t in t1] == [("見", "み"), ("つけた", "")]

    t2 = split_kanji_okurigana("諦める", "あきらめる")
    assert [(t.surface, t.reading) for t in t2] == [("諦", "あきら"), ("める", "")]

    # Compound word with internal okurigana
    t3 = split_kanji_okurigana("言い訳", "イイワケ")
    assert [(t.surface, t.reading) for t in t3] == [
        ("言", "い"),
        ("い", ""),
        ("訳", "わけ"),
    ]

    # Prefix + Kanji + Suffix
    t4 = split_kanji_okurigana("お兄さん", "オニイサン")
    assert [(t.surface, t.reading) for t in t4] == [
        ("お", ""),
        ("兄", "にい"),
        ("さん", ""),
    ]


def test_kana_romaji_and_english_tokenization() -> None:
    assert katakana_to_hiragana("アイウエオ・ヴァイオリン") == "あいうえお・ゔぁいおりん"
    assert hiragana_to_romaji("あきらめる") == "akirameru"
    assert hiragana_to_romaji("いっちゃった") == "itchatta"

    en_text = "We can't afford to give up right now, can we?!  "
    en_tokens = tokenize_text(en_text, language="en")
    assert "".join(t.surface for t in en_tokens) == en_text
    assert all(t.reading == "" for t in en_tokens)


def test_offline_dictionary_and_phrase_heuristics() -> None:
    cue_text = "せっかく見つけた夢だから、ここで諦めるわけにはいかない。"
    meta = analyze_word_in_context(cue_text, "見つけた", 4, 8, language="ja")
    assert meta["lemma"] == "見つける"
    assert meta["reading"] in ("みつけた", "みつける")
    assert meta["romaji_or_ipa"]

    meanings = lookup_offline("見つけた", lemma=meta["lemma"], reading=meta["reading"], language="ja")
    assert any("找到" in m or "发现" in m for m in meanings)

    colloq = lookup_offline("ちゃう", language="ja")
    assert any("てしまう" in m for m in colloq)

    phrases = extract_heuristic_phrases(cue_text, language="ja")
    assert len(phrases) >= 1
    assert any("わけにはいかない" in p.surface for p in phrases)
    for p in phrases:
        assert cue_text[p.char_start : p.char_end] == p.surface


# ---------------------------------------------------------------------------
# 2. Calibrator Diff Merge, Index Alignment, Overlap Dedupe & Bounds Safety
# ---------------------------------------------------------------------------


def test_calibrator_diff_merge_and_index_safety() -> None:
    cue = Cue(
        index=0,
        start_ms=1000,
        end_ms=4000,
        text="せっかく見つけた夢だから、何があっても諦めるわけにはいかない。",
    )
    populate_cues_tokens([cue], language="ja")

    diff_payload: dict[str, Any] = {
        "index": 0,
        "reading_fixes": [
            # Polyphone override: 何 (なに -> なん)
            {"surface": "何", "wrong_reading": "なに", "right_reading": "なん"},
        ],
        "phrases": [
            # Drifted indices (-5, 999) -> must auto-locate exact char_start/char_end
            {
                "surface": "諦めるわけにはいかない",
                "char_start": -5,
                "char_end": 999,
                "reading": "アキラメルワケニハイカナイ",
                "meaning_zh": "绝不能放弃",
                "note": "〜わけにはいかない",
            },
            # Overlapping shorter span -> must be deduplicated cleanly
            {
                "surface": "わけにはいかない",
                "char_start": 22,
                "char_end": 30,
                "reading": "わけにはいかない",
                "meaning_zh": "不能……",
                "note": "重叠子串应被去重",
            },
            # Hallucinated phrase not in cue.text -> must be discarded without crashing
            {
                "surface": "存在しないフレーズ",
                "char_start": 0,
                "char_end": 9,
                "reading": "そんざいしない",
                "meaning_zh": "幻觉词组",
                "note": "",
            },
            # Earlier non-overlapping phrase with missing char_start/char_end
            {
                "surface": "何があっても",
                "meaning_zh": "无论发生什么",
                "note": "疑问词＋があっても：表无条件让步",
            },
        ],
    }

    updated = apply_diff_to_cue(cue, diff_payload, language="ja")

    # Lossless token reconstruction still strictly holds
    assert "".join(t.surface for t in updated.tokens) == cue.text

    # Polyphone 何 was updated to なん
    nani_tokens = [t for t in updated.tokens if t.surface == "何"]
    assert nani_tokens and nani_tokens[0].reading == "なん"

    # Phrases validated, sorted ascending, non-overlapping, hallucination dropped
    assert [p.surface for p in updated.phrases] == ["何があっても", "諦めるわけにはいかない"]
    for p in updated.phrases:
        assert 0 <= p.char_start < p.char_end <= len(cue.text)
        assert cue.text[p.char_start : p.char_end] == p.surface
    assert updated.phrases[0].char_end <= updated.phrases[1].char_start
    assert updated.phrases[1].reading == "あきらめるわけにはいかない"


@pytest.mark.asyncio
async def test_calibrate_cache_with_mocked_router(monkeypatch: pytest.MonkeyPatch) -> None:
    cache = EchoCacheV1(
        language="ja",
        cues=[
            Cue(index=0, start_ms=0, end_ms=2000, text="今日は大人しく帰るしかない。"),
        ],
    )

    async def fake_complete(dimension: str, prompt: str, system_prompt: str = "", timeout: float = 90.0):
        resp = {
            "items": [
                {
                    "index": 0,
                    "reading_fixes": [
                        {"surface": "大人しく", "right_reading": "おとなしく"}
                    ],
                    "phrases": [
                        {
                            "surface": "帰るしかない",
                            "meaning_zh": "只能回去了",
                            "note": "〜しかない：别无选择",
                        }
                    ],
                }
            ]
        }
        return json.dumps(resp, ensure_ascii=False), "codex"

    monkeypatch.setattr("app.ai.calibrator.ai_router.active_routes", lambda: {"batch": "codex", "ask": "agy", "fast": "openai_compat"})
    monkeypatch.setattr("app.ai.calibrator.ai_router.complete", fake_complete)

    out_cache, count, provider = await calibrate_cache(cache)
    assert count == 1
    assert provider == "codex"
    assert "calibrated:codex" in out_cache.generated_by
    c0 = out_cache.cues[0]
    assert "".join(t.surface for t in c0.tokens) == c0.text
    assert any(t.surface == "大人" and t.reading == "おとな" for t in c0.tokens)
    assert len(c0.phrases) == 1
    assert c0.text[c0.phrases[0].char_start : c0.phrases[0].char_end] == "帰るしかない"


# ---------------------------------------------------------------------------
# 3. MultiChannelRouter Fallback Chain & Windows Subprocess Wrapper
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_router_fallback_chain_on_primary_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    router = MultiChannelRouter()

    monkeypatch.setattr(settings, "batch_provider", "codex")
    monkeypatch.setattr(settings, "fallback_chain", ["codex", "agy", "openai_compat"])
    monkeypatch.setattr(
        router,
        "probe_channels",
        lambda: {
            "codex": True,
            "agy": True,
            "claude": False,
            "opencode": False,
            "custom": False,
            "openai_compat": True,
        },
    )

    call_order: list[str] = []

    async def fake_invoke(provider: str, dimension: str, prompt: str, system_prompt: str, timeout: float) -> str:
        call_order.append(provider)
        if provider == "codex":
            raise RuntimeError("Simulated codex failure")
        if provider == "agy":
            return "calibrated response from agy"
        return "from openai_compat"

    monkeypatch.setattr(router, "_invoke_provider", fake_invoke)

    text, used = await router.complete("batch", "test prompt")
    assert used == "agy"
    assert text == "calibrated response from agy"
    assert call_order == ["codex", "agy"]


def test_windows_ps1_and_cmd_safe_wrapper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.ai.router.os.name", "nt")
    ps1_file = tmp_path / "codex.ps1"
    cmd_file = tmp_path / "codex.cmd"
    ps1_file.write_text("# ps1", encoding="utf-8")
    cmd_file.write_text("@echo off", encoding="utf-8")

    # Prefers sibling .cmd via cmd.exe /d /c to prevent WinError 193
    argv = _prepare_windows_safe_argv(str(ps1_file), ["exec", "--skip-git-repo-check", "-"])
    assert argv[:3] == ["cmd.exe", "/d", "/c"]
    assert argv[3] == str(cmd_file)


# ---------------------------------------------------------------------------
# 4. /api/ai/ask Context Assembly (+/- 3 Cues + Selection) & SSE Streaming
# ---------------------------------------------------------------------------


def test_ask_ai_context_window_and_sse_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temp_store = SessionStore(root_dir=tmp_path)
    temp_logger = StudyLogger(db_path=tmp_path / "study.sqlite")
    monkeypatch.setattr("app.api.ai.session_store", temp_store)
    monkeypatch.setattr("app.api.ai.study_logger", temp_logger)
    monkeypatch.setattr("app.api.study.study_logger", temp_logger)
    monkeypatch.setattr("app.api.lookup.study_logger", temp_logger)

    cues = [
        Cue(index=i, start_ms=i * 1000, end_ms=(i + 1) * 1000, text=f"第{i}句のセリフです。")
        for i in range(10)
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

    ask_req = AskAIRequest(
        session_id="ep01",
        language="ja",
        cue_index=5,
        question="ここのニュアンスを教えて",
        selection_surface="セリフ",
        selection_meaning="台词",
    )
    prompt, curr_cue, window = build_ask_context_prompt(ask_req)

    # Must contain cues 2, 3, 4, 5, 6, 7, 8 (current cue 5 +/- 3 cues) and exclude 0, 1, 9
    assert curr_cue is not None and curr_cue.index == 5
    assert [c.index for c in window] == [2, 3, 4, 5, 6, 7, 8]
    for idx in (2, 3, 4, 5, 6, 7, 8):
        assert f"第{idx}句のセリフです。" in prompt
    assert "第0句のセリフです。" not in prompt
    assert "第9句のセリフです。" not in prompt
    assert "【当前选中词组】セリフ" in prompt

    # Verify SSE streaming endpoint via FastAPI TestClient
    async def fake_stream_ask(prompt: str, system_prompt: str = "", timeout: float = 60.0):
        yield "「セリフ」は", "agy"
        yield "役者の台詞を指します。", "agy"

    monkeypatch.setattr("app.api.ai.ai_router.stream_ask", fake_stream_ask)

    app = FastAPI()
    app.include_router(ai_api_router)
    app.include_router(lookup_api_router)
    app.include_router(study_api_router)
    client = TestClient(app)

    with client.stream("POST", "/api/ai/ask", json=ask_req.model_dump()) as resp:
        assert resp.status_code == 200
        raw_sse = "".join(resp.iter_text())

    events = [
        json.loads(line[5:].strip())
        for line in raw_sse.splitlines()
        if line.startswith("data:")
    ]
    assert events[0] == {"delta": "「セリフ」は"}
    assert events[1] == {"delta": "役者の台詞を指します。"}
    assert events[-1] == {"done": True, "provider": "agy"}

    # Verify word lookup endpoint offline speed & response schema
    lookup_resp = client.post(
        "/api/lookup/word",
        json={
            "session_id": "ep01",
            "language": "ja",
            "cue_index": 0,
            "cue_text": "せっかく見つけた夢だから、ここで諦めるわけにはいかない。",
            "surface": "諦める",
            "char_start": 16,
            "char_end": 19,
            "include_context": False,
        },
    )
    assert lookup_resp.status_code == 200
    body = lookup_resp.json()
    assert body["lemma"] == "諦める"
    assert body["reading"] == "あきらめる"
    assert any("放弃" in m for m in body["dict_meanings"])


# ---------------------------------------------------------------------------
# 5. Study Logger Events & Bookmark Toggle Persistence
# ---------------------------------------------------------------------------


def test_study_logger_events_and_bookmarks_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "study.sqlite"
    logger1 = StudyLogger(db_path=db_file)

    # Log structured events
    ev_id = logger1.log_event(
        StudyEventRequest(
            event_type="phrase_click",
            session_id="ep01",
            language="ja",
            surface="諦めるわけにはいかない",
            reading="あきらめるわけにはいかない",
            meaning="绝不能放弃",
            cue_text="せっかく見つけた夢だから、ここで諦めるわけにはいかない。",
        )
    )
    assert ev_id >= 1

    # Bookmark add -> persist -> reload in fresh StudyLogger instance -> remove
    added = logger1.toggle_bookmark(
        language="ja",
        surface="諦めるわけにはいかない",
        reading="あきらめるわけにはいかない",
        meaning="绝不能放弃",
        cue_text="せっかく見つけた夢だから、ここで諦めるわけにはいかない。",
    )
    assert added is True

    logger2 = StudyLogger(db_path=db_file)
    items = logger2.list_bookmarks()
    assert len(items) == 1
    assert items[0].key == "ja:諦めるわけにはいかない"
    assert items[0].meaning == "绝不能放弃"

    events = logger2.list_events(event_type="phrase_click")
    assert len(events) == 1
    assert events[0]["surface"] == "諦めるわけにはいかない"

    # Toggle off removes bookmark
    removed = logger2.toggle_bookmark(
        language="ja",
        surface="諦めるわけにはいかない",
    )
    assert removed is False
    assert logger2.list_bookmarks() == []
