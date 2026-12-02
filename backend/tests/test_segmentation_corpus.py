from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.ai import router as ai_api_router
from app.api.settings_api import router as settings_api_router
from app.api.study import router as study_api_router
from app.config import settings
from app.nlp.phrase_heuristics import extract_heuristic_phrases
from app.nlp.tokenizer import (
    analyze_word_in_context,
    has_kanji,
    is_hiragana,
    tokenize_text,
)
from app.schemas import Cue, EchoCacheV1, StudyEventRequest
from app.session_store import SessionRecord, SessionStore
from app.study.logger import StudyLogger
from app.study.rule_feedback import RuleFeedbackStore


@pytest.mark.parametrize(
    ("cue_text", "surface", "expected_lemma"),
    [
        # User-reported Ouran High School Host Club passive inflection case
        ("下賤の民と蔑まれるかもしれない", "蔑まれる", "蔑む"),
        # Godan / Ichidan passive, causative, potential, colloquial contractions
        ("先生に褒められたよ", "褒められた", "褒める"),
        ("無理やり行かされるなんて聞いてない", "行かされる", "行く"),
        ("もうこれ以上食べられない", "食べられない", "食べる"),
        ("つい本当のことを言っちゃった", "言っちゃった", "言う"),
        ("一人で泣かされたまま帰った", "泣かされた", "泣く"),
        ("誰かに盗まれたかもしれない", "盗まれた", "盗む"),
    ],
)
def test_japanese_passive_causative_and_colloquial_lemma_resolution(
    cue_text: str, surface: str, expected_lemma: str
) -> None:
    start = cue_text.index(surface)
    end = start + len(surface)
    meta = analyze_word_in_context(cue_text, surface, start, end, language="ja")
    assert meta["lemma"] == expected_lemma, (
        f"Expected {surface!r} in {cue_text!r} to resolve to {expected_lemma!r}, got {meta!r}"
    )

    # Verify lossless ruby token invariants on the full sentence
    tokens = tokenize_text(cue_text, language="ja")
    assert "".join(t.surface for t in tokens) == cue_text
    for tok in tokens:
        if not has_kanji(tok.surface):
            assert tok.reading == ""
        elif tok.reading:
            assert all(is_hiragana(c) or c == "ー" for c in tok.reading)


def test_passive_verb_heuristic_phrase_span() -> None:
    text = "下賤の民と蔑まれるかもしれない"
    phrases = extract_heuristic_phrases(text, language="ja")
    assert any("蔑まれるかもしれない" in p.surface for p in phrases)
    for p in phrases:
        assert text[p.char_start : p.char_end] == p.surface

    # Proverb polyphone check: 郷に入っては -> 入[い], NOT 入[はい]
    proverb_tokens = tokenize_text("郷に入っては 郷に従え", language="ja")
    iru_toks = [t for t in proverb_tokens if t.surface == "入"]
    assert iru_toks and iru_toks[0].reading == "い"


def test_recompute_with_discussion_logs_rule_feedback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temp_store = SessionStore(root_dir=tmp_path)
    feedback_store = RuleFeedbackStore(file_path=tmp_path / "rule_feedback.jsonl")
    monkeypatch.setattr("app.api.ai.session_store", temp_store)
    monkeypatch.setattr("app.api.ai.rule_feedback_store", feedback_store)
    monkeypatch.setattr("app.api.study.rule_feedback_store", feedback_store)

    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=3000,
        text="下賤の民と蔑まれるかもしれない",
        translation="也许会像卑贱的平民一样受人轻视",
    )
    rec = SessionRecord(
        session_id="ouran_ep01",
        title="桜蘭高校ホスト部",
        episode="EP01",
        language="ja",
        source_kind="local",
        video_path=str(tmp_path / "ep01.mp4"),
        subtitle_path=None,
        cache_path=str(tmp_path / "ep01.echo.cache.json"),
        cache_hit=True,
        enriched=True,
        data=EchoCacheV1(language="ja", cues=[cue]),
    )
    temp_store.upsert(rec)

    async def fake_complete(
        dimension: str, prompt: str, system_prompt: str = "", timeout: float = 90.0
    ) -> tuple[str, str]:
        # Verify discussion context & instruction were injected into prompt
        assert "蔑まれる是五段动词蔑む的被动形" in prompt
        payload = {
            "items": [
                {
                    "index": 0,
                    "reading_fixes": [{"surface": "蔑", "right_reading": "さげす"}],
                    "phrases": [
                        {
                            "surface": "蔑まれるかもしれない",
                            "meaning_zh": "也许会被人轻视",
                            "note": "蔑む（さげすむ）被动形＋かもしれない",
                        }
                    ],
                }
            ]
        }
        return json.dumps(payload, ensure_ascii=False), "codex"

    monkeypatch.setattr(
        "app.ai.calibrator.ai_router.active_routes",
        lambda: {"batch": "codex", "ask": "codex", "fast": "codex"},
    )
    monkeypatch.setattr("app.ai.calibrator.ai_router.complete", fake_complete)

    app = FastAPI()
    app.include_router(ai_api_router)
    app.include_router(study_api_router)
    client = TestClient(app)

    resp = client.post(
        "/api/sessions/ouran_ep01/cues/0/recompute",
        json={
            "instruction": "把蔑まれるかもしれない合并为一个短语块",
            "discussion": [
                {"role": "user", "text": "蔑まれる为什么这么切分？"},
                {"role": "ai", "text": "蔑まれる是五段动词蔑む的被动形，整体作谓语。"},
            ],
            "record_feedback": True,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "codex"
    assert body["feedback_logged"] is True
    assert body["cue"]["phrases"][0]["surface"] == "蔑まれるかもしれない"

    # Check rule feedback ledger endpoint
    fb_resp = client.get("/api/study/rule-feedback")
    assert fb_resp.status_code == 200
    fb_data = fb_resp.json()
    assert fb_data["count"] == 1
    assert fb_data["entries"][0]["cue_text"] == "下賤の民と蔑まれるかもしれない"
    assert fb_data["entries"][0]["instruction"] == "把蔑まれるかもしれない合并为一个短语块"


def test_settings_and_study_summary_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_env = tmp_path / ".env"
    fake_env.write_text("ECHO_MEDIA_ROOT=./media\n", encoding="utf-8")
    monkeypatch.setattr("app.api.settings_api.WORKSPACE_ROOT", tmp_path)

    temp_logger = StudyLogger(db_path=tmp_path / "study.sqlite")
    temp_feedback = RuleFeedbackStore(file_path=tmp_path / "feedback.jsonl")
    monkeypatch.setattr("app.api.study.study_logger", temp_logger)
    monkeypatch.setattr("app.api.study.rule_feedback_store", temp_feedback)

    temp_logger.log_event(
        StudyEventRequest(
            event_type="episode_open",
            session_id="ep01",
            language="ja",
            payload={"title": "樱兰高校男公关部 · EP01"},
        )
    )
    temp_logger.log_event(
        StudyEventRequest(
            event_type="cue_complete",
            session_id="ep01",
            language="ja",
            cue_text="下賤の民と蔑まれるかもしれない",
        )
    )
    temp_logger.log_event(
        StudyEventRequest(
            event_type="word_lookup",
            session_id="ep01",
            language="ja",
            surface="蔑まれる",
            cue_text="下賤の民と蔑まれるかもしれない",
        )
    )
    temp_logger.toggle_bookmark(
        language="ja",
        surface="下賤の民",
        reading="げせんのたみ",
        meaning="卑贱的平民",
        cue_text="下賤の民と蔑まれるかもしれない",
        bookmarked=True,
    )

    app = FastAPI()
    app.include_router(settings_api_router)
    app.include_router(study_api_router)
    client = TestClient(app)

    get_res = client.get("/api/settings")
    assert get_res.status_code == 200
    assert "ai_channels" in get_res.json()

    # Save two anime sentences under the same grammar point -> must consolidate into 1 note with 2 examples
    note1 = client.post(
        "/api/study/notes",
        json={
            "language": "ja",
            "title": "〜かもしれない",
            "summary": "表不确定推测（约30%-50%可能性），前接简体形。",
            "cue_text": "下賤の民と蔑まれるかもしれない",
            "cue_translation": "也许会被当作卑贱的平民轻视",
            "source_title": "樱兰 EP01",
        },
    )
    assert note1.status_code == 200
    note2 = client.post(
        "/api/study/notes",
        json={
            "language": "ja",
            "title": "〜かもしれない",
            "summary": "表不确定推测（约30%-50%可能性），前接简体形。",
            "cue_text": "誰かに盗まれたかもしれない",
            "cue_translation": "也许被谁偷走了",
            "source_title": "樱兰 EP02",
        },
    )
    assert note2.status_code == 200
    assert len(note2.json()["examples"]) == 2

    # Test daily study summary & bookmark removal
    sum_res = client.get("/api/study/summary")
    assert sum_res.status_code == 200
    summary: dict[str, Any] = sum_res.json()
    assert summary["bookmarks_total"] == 1
    assert summary["words_looked_up"] == 1
    assert summary["words_exposed"] >= 1
    assert len(summary["daily_trend"]) == 7
    assert len(summary["knowledge_notes"]) == 1
    assert "收藏生词与短语" in summary["markdown_digest"]
    assert "〜かもしれない" in summary["markdown_digest"]

    del_res = client.delete("/api/study/bookmarks", params={"key": "ja:下賤の民"})
    assert del_res.status_code == 200
    assert del_res.json()["bookmarks"] == []
