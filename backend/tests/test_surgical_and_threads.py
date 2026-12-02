from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai.calibrator import propose_surgical_cue_patch, recompute_single_cue
from app.api.ai import router as ai_api_router
from app.api.study import router as study_api_router
from app.cache.manager import compute_line_hash as cache_line_hash
from app.config import settings
from app.schemas import Cue, EchoCacheV1, PhraseChunk, RubyToken
from app.session_store import SessionRecord, SessionStore
from app.study.logger import StudyLogger
from app.study.rule_feedback import RuleFeedbackStore


def _build_test_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, SessionStore, StudyLogger, RuleFeedbackStore]:
    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", data_dir)

    store = SessionStore(root_dir=data_dir)
    logger = StudyLogger(db_path=data_dir / "study.sqlite")
    fb_store = RuleFeedbackStore(file_path=data_dir / "rule_feedback.jsonl")

    monkeypatch.setattr("app.api.ai.session_store", store)
    monkeypatch.setattr("app.api.ai.study_logger", logger)
    monkeypatch.setattr("app.api.ai.rule_feedback_store", fb_store)
    monkeypatch.setattr("app.api.study.study_logger", logger)
    monkeypatch.setattr("app.api.study.rule_feedback_store", fb_store)

    app = FastAPI()
    app.include_router(ai_api_router)
    app.include_router(study_api_router)
    return TestClient(app), store, logger, fb_store


# ---------------------------------------------------------------------------
# 1. Per-Sentence Discussion Persistence (GET / PUT / DELETE /api/study/discussions)
# ---------------------------------------------------------------------------


def test_cue_discussions_crud_and_zero_ghost_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _store, logger, _fb = _build_test_client(tmp_path, monkeypatch)
    sid = "sess-disc-01"
    cue_text_a = "今日から明日にかけて雨が降る。"
    cue_text_b = "もう少し調べてあげて。"

    # Initially empty
    r0 = client.get("/api/study/discussions", params={"session_id": sid})
    assert r0.status_code == 200
    assert r0.json() == {"session_id": sid, "threads": {}}

    # Save thread A (auto-hash from cue_text)
    put_a = client.put(
        "/api/study/discussions",
        json={
            "session_id": sid,
            "language": "ja",
            "cue_text": cue_text_a,
            "messages": [
                {"role": "user", "text": "明日の読み方は？"},
                {"role": "ai", "text": "ここはあしたです。"},
                {"role": "user", "text": "   "},  # blank message ignored
            ],
        },
    )
    assert put_a.status_code == 200
    lh_a = cache_line_hash("ja", cue_text_a)
    assert put_a.json() == {"ok": True, "line_hash": lh_a, "count": 2}

    # Save thread B with explicit line_hash
    put_b = client.put(
        "/api/study/discussions",
        json={
            "session_id": sid,
            "language": "ja",
            "line_hash": "custom-hash-b",
            "cue_text": cue_text_b,
            "messages": [{"role": "user", "text": "あげてを繋げて"}],
        },
    )
    assert put_b.status_code == 200
    assert put_b.json()["count"] == 1

    # List returns both non-empty threads
    listed = client.get("/api/study/discussions", params={"session_id": sid}).json()
    assert set(listed["threads"].keys()) == {lh_a, "custom-hash-b"}
    assert len(listed["threads"][lh_a]) == 2

    # Saving empty messages deletes row completely
    clear_a = client.put(
        "/api/study/discussions",
        json={
            "session_id": sid,
            "language": "ja",
            "cue_text": cue_text_a,
            "messages": [],
        },
    )
    assert clear_a.status_code == 200
    assert clear_a.json()["count"] == 0

    listed_after_clear = client.get("/api/study/discussions", params={"session_id": sid}).json()
    assert lh_a not in listed_after_clear["threads"]
    assert "custom-hash-b" in listed_after_clear["threads"]

    # DELETE by cue_text removes thread B even if caller didn't pass custom line_hash
    del_b = client.delete(
        "/api/study/discussions",
        params={"session_id": sid, "cue_text": cue_text_b, "language": "ja"},
    )
    assert del_b.status_code == 200
    assert del_b.json() == {"ok": True}

    # Verify fresh StudyLogger sees zero rows
    fresh_logger = StudyLogger(db_path=logger.db_path)
    assert fresh_logger.list_cue_discussions(sid) == {}


# ---------------------------------------------------------------------------
# 2. Direct Zero-LLM Cue Patch (PATCH /api/sessions/{sid}/cues/{idx})
# ---------------------------------------------------------------------------


def test_direct_update_cue_tokens_phrases_translation_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, store, _logger, fb_store = _build_test_client(tmp_path, monkeypatch)
    cache_fp = tmp_path / "ep01.echo.cache.json"

    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=3000,
        text="今日は明日まで調べてあげて。",
        translation="今天到明天为止帮忙查一下。",
        tokens=[
            RubyToken(surface="今日", reading="きょう"),
            RubyToken(surface="は", reading=""),
            RubyToken(surface="明日", reading="あす"),
            RubyToken(surface="まで", reading=""),
            RubyToken(surface="調", reading="しら"),
            RubyToken(surface="べて", reading=""),
            RubyToken(surface="あ", reading=""),
            RubyToken(surface="げ", reading=""),
            RubyToken(surface="て", reading=""),
            RubyToken(surface="。", reading=""),
        ],
        phrases=[
            PhraseChunk(
                surface="調べてあげて",
                char_start=6,
                char_end=12,
                reading="しらべてあげて",
                meaning_zh="帮忙查一下",
                note="〜てあげる",
            )
        ],
    )
    rec = SessionRecord(
        session_id="sess-patch-01",
        title="Patch Test",
        episode="EP01",
        language="ja",
        source_kind="local",
        video_path=None,
        subtitle_path=None,
        cache_path=str(cache_fp),
        cache_hit=False,
        enriched=False,
        data=EchoCacheV1(language="ja", cues=[cue]),
    )
    store.upsert(rec)

    # 1) Mismatched token concatenation returns 400
    bad_resp = client.patch(
        "/api/sessions/sess-patch-01/cues/0",
        json={"tokens": [{"surface": "今日", "reading": "きょう"}]},
    )
    assert bad_resp.status_code == 400

    # 2) Valid merge (あ+げ+て -> あげて), reading edit (明日 -> あした), 今日 untouched, translation + phrase upsert
    ok_resp = client.patch(
        "/api/sessions/sess-patch-01/cues/0",
        json={
            "translation": "今天请一直调查到明天。",
            "tokens": [
                {"surface": "今日", "reading": "きょう"},
                {"surface": "は", "reading": ""},
                {"surface": "明日", "reading": "アシタ"},  # katakana normalized to hiragana
                {"surface": "まで", "reading": ""},
                {"surface": "調", "reading": "しら"},
                {"surface": "べて", "reading": ""},
                {"surface": "あげて", "reading": "ignored"},  # non-kanji stripped to ""
                {"surface": "。", "reading": ""},
            ],
            "phrases": [
                {
                    "surface": "調べてあげて",
                    "char_start": 0,  # deliberately wrong -> auto-aligned
                    "char_end": 1,
                    "reading": "",
                    "meaning_zh": "",  # empty -> defaults to 重点表达
                    "note": "手动高亮",
                }
            ],
            "source_label": "manual",
        },
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["cache_saved"] is True
    assert body["provider"] == "manual"
    assert body["feedback_logged"] is True

    updated_cue = body["cue"]
    assert updated_cue["translation"] == "今天请一直调查到明天。"
    assert updated_cue["line_hash"] == cache_line_hash("ja", "今日は明日まで調べてあげて。")

    toks = updated_cue["tokens"]
    assert "".join(t["surface"] for t in toks) == "今日は明日まで調べてあげて。"
    assert next(t for t in toks if t["surface"] == "今日")["reading"] == "きょう"
    assert next(t for t in toks if t["surface"] == "明日")["reading"] == "あした"
    assert next(t for t in toks if t["surface"] == "あげて")["reading"] == ""

    assert len(updated_cue["phrases"]) == 1
    p0 = updated_cue["phrases"][0]
    assert p0["surface"] == "調べてあげて"
    assert p0["char_start"] == 7 and p0["char_end"] == 13
    assert p0["meaning_zh"] == "重点表达"

    # Verify .echo.cache.json persisted on disk
    assert cache_fp.exists()
    persisted = json.loads(cache_fp.read_text(encoding="utf-8"))
    assert persisted["cues"][0]["translation"] == "今天请一直调查到明天。"
    assert any(t["surface"] == "あげて" for t in persisted["cues"][0]["tokens"])
    assert fb_store.count() == 1

    # 3) Remove all phrases via phrases=[]
    clear_ph = client.patch(
        "/api/sessions/sess-patch-01/cues/0",
        json={"phrases": [], "source_label": "surgical_patch"},
    )
    assert clear_ph.status_code == 200
    assert clear_ph.json()["cue"]["phrases"] == []
    assert clear_ph.json()["provider"] == "surgical_patch"


# ---------------------------------------------------------------------------
# 3. recompute_single_cue preserves pre-existing verified readings
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recompute_single_cue_preserves_existing_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=2000,
        text="明日もここで待ってるよ。",
        tokens=[
            RubyToken(surface="明日", reading="あした"),
            RubyToken(surface="も", reading=""),
            RubyToken(surface="ここで", reading=""),
            RubyToken(surface="待", reading="ま"),
            RubyToken(surface="ってるよ。", reading=""),
        ],
    )

    async def fake_complete(dimension: str, prompt: str, system_prompt: str = "", timeout: float = 60.0):
        # LLM only adds a phrase without touching 明日
        return (
            json.dumps(
                {
                    "index": 0,
                    "reading_fixes": [],
                    "phrases": [
                        {
                            "surface": "待ってる",
                            "meaning_zh": "一直在等",
                            "note": "〜ている口语缩约",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            "codex",
        )

    monkeypatch.setattr("app.ai.calibrator.ai_router.complete", fake_complete)

    updated, provider = await recompute_single_cue([cue], 0, language="ja")
    assert provider == "codex"
    assert updated.line_hash == cache_line_hash("ja", cue.text)
    # 明日[あした] must remain あした (not overwritten by SudachiPy's あす!)
    ashita_tok = next(t for t in updated.tokens if t.surface == "明日")
    assert ashita_tok.reading == "あした"
    assert [p.surface for p in updated.phrases] == ["待ってる"]


# ---------------------------------------------------------------------------
# 4. propose_surgical_cue_patch & /propose-patch endpoint
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_propose_surgical_cue_patch_and_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cue = Cue(
        index=0,
        start_ms=0,
        end_ms=3000,
        text="明日は調べてあげてね。",
        translation="明天调查一下吧。",
        tokens=[
            RubyToken(surface="明日", reading="あす"),
            RubyToken(surface="は", reading=""),
            RubyToken(surface="調", reading="しら"),
            RubyToken(surface="べて", reading=""),
            RubyToken(surface="あ", reading=""),
            RubyToken(surface="げ", reading=""),
            RubyToken(surface="て", reading=""),
            RubyToken(surface="ね。", reading=""),
        ],
        phrases=[
            PhraseChunk(
                surface="ね。",
                char_start=9,
                char_end=11,
                reading="ね。",
                meaning_zh="语气词",
                note="",
            )
        ],
    )

    async def fake_complete(dimension: str, prompt: str, system_prompt: str = "", timeout: float = 60.0):
        assert "用户意图最高优先级" in system_prompt
        assert "微创冻结原则" in system_prompt
        payload = {
            "token_edits": [
                {
                    "target_substring": "明日",
                    "tokens": [{"surface": "明日", "reading": "あした"}],
                },
                {
                    "target_substring": "あげて",
                    "tokens": [{"surface": "あげて", "reading": ""}],
                },
                {
                    # No-op edit should be skipped
                    "target_substring": "は",
                    "tokens": [{"surface": "は", "reading": ""}],
                },
            ],
            "phrase_upserts": [
                {
                    "surface": "調べてあげて",
                    "reading": "しらべてあげて",
                    "meaning_zh": "替对方查一下",
                    "note": "〜てあげる：为别人做某事",
                }
            ],
            "phrase_removals": ["ね。"],
            "translation": "明天帮着查一下吧。",
        }
        return json.dumps(payload, ensure_ascii=False), "agy"

    monkeypatch.setattr("app.ai.calibrator.ai_router.complete", fake_complete)

    ops, provider = await propose_surgical_cue_patch(
        [cue],
        0,
        language="ja",
        discussion=[
            {"role": "user", "text": "明日念あした，あげて合并成一个词，把調べてあげて标成重点短语，去掉ね。，译文改成帮着查一下"}
        ],
    )
    assert provider == "agy"
    assert [op.kind for op in ops] == [
        "token_span",
        "token_span",
        "phrase_upsert",
        "phrase_remove",
        "translation",
    ]

    op_ashita, op_agete, op_phrase, op_remove, op_trans = ops
    assert op_ashita.before == "明日(あす)"
    assert op_ashita.after == "明日(あした)"
    assert op_ashita.char_start == 0 and op_ashita.char_end == 2
    assert [(t.surface, t.reading) for t in op_ashita.replacement_tokens] == [("明日", "あした")]

    assert op_agete.before == "あ · げ · て"
    assert op_agete.after == "あげて"
    assert op_agete.char_start == 6 and op_agete.char_end == 9
    assert [(t.surface, t.reading) for t in op_agete.replacement_tokens] == [("あげて", "")]

    assert op_phrase.phrase is not None
    assert op_phrase.phrase.surface == "調べてあげて"
    assert op_phrase.phrase.char_start == 3 and op_phrase.phrase.char_end == 9

    assert op_remove.remove_surface == "ね。"
    assert op_trans.translation == "明天帮着查一下吧。"

    # Also test FastAPI endpoint
    client, store, _logger, _fb = _build_test_client(tmp_path, monkeypatch)
    store.upsert(
        SessionRecord(
            session_id="sess-propose-01",
            title="Propose Test",
            episode="EP01",
            language="ja",
            source_kind="local",
            video_path=None,
            subtitle_path=None,
            cache_path=None,
            cache_hit=False,
            enriched=False,
            data=EchoCacheV1(language="ja", cues=[cue]),
        )
    )
    resp = client.post(
        "/api/sessions/sess-propose-01/cues/0/propose-patch",
        json={
            "discussion": [{"role": "user", "text": "明日读あした"}],
            "instruction": "仅修改讨论提到的部分",
        },
    )
    assert resp.status_code == 200
    r_json = resp.json()
    assert r_json["cue_index"] == 0
    assert r_json["provider"] == "agy"
    assert len(r_json["ops"]) == 5


# ---------------------------------------------------------------------------
# 5. Neural TTS endpoint with disk cache (/api/tts)
# ---------------------------------------------------------------------------


def test_tts_endpoint_disk_cache_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _store, _logger, _fb = _build_test_client(tmp_path, monkeypatch)
    calls: list[tuple[str, str, str]] = []

    class FakeCommunicate:
        def __init__(self, text: str, voice: str, rate: str) -> None:
            self.text = text
            self.voice = voice
            self.rate = rate
            calls.append((text, voice, rate))

        async def save(self, out_path: str) -> None:
            Path(out_path).write_bytes(b"ID3" + b"\x00" * 200)

    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=FakeCommunicate))

    r1 = client.get("/api/tts", params={"text": "おはようございます", "lang": "ja", "rate": 0.75})
    assert r1.status_code == 200
    assert r1.headers["content-type"].startswith("audio/mpeg")
    assert len(r1.content) == 203
    assert calls == [("おはようございます", "ja-JP-NanamiNeural", "-25%")]

    expected_key = hashlib.sha256(
        "v1|ja-JP-NanamiNeural|-25%|おはようございます".encode("utf-8")
    ).hexdigest()
    cached_file = settings.data_dir / "tts_cache" / f"{expected_key}.mp3"
    assert cached_file.exists()

    # Second call hits disk cache (no additional edge_tts call)
    r2 = client.get("/api/tts", params={"text": "おはようございます", "lang": "ja", "rate": 0.75})
    assert r2.status_code == 200
    assert len(calls) == 1

    # Offline / error returns 503 cleanly
    class FailingCommunicate:
        def __init__(self, text: str, voice: str, rate: str) -> None:
            pass

        async def save(self, out_path: str) -> None:
            raise RuntimeError("network offline")

    monkeypatch.setitem(sys.modules, "edge_tts", SimpleNamespace(Communicate=FailingCommunicate))
    r3 = client.get("/api/tts", params={"text": "Hello world", "lang": "en", "rate": 1.0})
    assert r3.status_code == 503
