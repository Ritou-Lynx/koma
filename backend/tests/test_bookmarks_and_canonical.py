from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.lookup import router as lookup_router
from app.api.study import router as study_router
from app.study.logger import StudyLogger


def _make_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, StudyLogger]:
    temp_logger = StudyLogger(db_path=tmp_path / "study.sqlite")
    monkeypatch.setattr("app.api.study.study_logger", temp_logger)
    monkeypatch.setattr("app.api.lookup.study_logger", temp_logger)

    app = FastAPI()
    app.include_router(lookup_router)
    app.include_router(study_router)
    return TestClient(app), temp_logger


def test_canonical_expression_resolution(tmp_path: Path, monkeypatch) -> None:
    client, _ = _make_client(tmp_path, monkeypatch)

    # 1. Polite negative fixed expression (without and with note hint)
    r_plain = client.get("/api/lookup/canonical", params={"surface": "申し分ありません", "lang": "ja"})
    assert r_plain.status_code == 200
    d_plain = r_plain.json()
    assert d_plain["surface"] == "申し分ありません"
    assert d_plain["canonical"] == "申し分ない"
    assert d_plain["canonical_reading"] == "もうしぶんない"
    assert d_plain["surface_reading"] == "もうしぶんありません"
    assert d_plain["is_variant"] is True
    assert "申し分ない" in d_plain["common_forms_note"]
    assert "申し分のない" in d_plain["common_forms_note"]

    r_hint = client.get(
        "/api/lookup/canonical",
        params={"surface": "申し分ありません", "lang": "ja", "note": "申し分ない的礼貌说法"},
    )
    assert r_hint.status_code == 200
    assert r_hint.json()["canonical"] == "申し分ない"
    assert r_hint.json()["is_variant"] is True

    # 2. Colloquial & auxiliary verb chain
    r_verb = client.get("/api/lookup/canonical", params={"surface": "食べちゃいました", "lang": "ja"})
    assert r_verb.status_code == 200
    assert r_verb.json()["canonical"] == "食べる"
    assert r_verb.json()["canonical_reading"] == "たべる"
    assert r_verb.json()["is_variant"] is True

    # 3. Suru-verb + teiru + masu
    r_suru = client.get("/api/lookup/canonical", params={"surface": "勉強しています", "lang": "ja"})
    assert r_suru.status_code == 200
    assert r_suru.json()["canonical"] == "勉強する"
    assert r_suru.json()["is_variant"] is True

    # 4. I-adjective & Na-adjective
    r_iadj = client.get("/api/lookup/canonical", params={"surface": "高かった", "lang": "ja"})
    assert r_iadj.status_code == 200
    assert r_iadj.json()["canonical"] == "高い"
    assert r_iadj.json()["is_variant"] is True

    r_naadj = client.get("/api/lookup/canonical", params={"surface": "静かでした", "lang": "ja"})
    assert r_naadj.status_code == 200
    assert r_naadj.json()["canonical"] == "静か"
    assert r_naadj.json()["is_variant"] is True

    # 5. Fixed greeting must stay intact
    r_greet = client.get("/api/lookup/canonical", params={"surface": "ありがとうございます", "lang": "ja"})
    assert r_greet.status_code == 200
    assert r_greet.json()["canonical"] == "ありがとうございます"
    assert r_greet.json()["is_variant"] is False

    # 6. English multi-word phrase & single word lemmatization
    r_en = client.get("/api/lookup/canonical", params={"surface": "took care of", "lang": "en"})
    assert r_en.status_code == 200
    d_en = r_en.json()
    assert d_en["canonical"] == "take care of"
    assert d_en["is_variant"] is True

    r_en2 = client.get("/api/lookup/canonical", params={"surface": "made up my mind", "lang": "en"})
    assert r_en2.status_code == 200
    assert r_en2.json()["canonical"] == "make up my mind"
    assert r_en2.json()["is_variant"] is True


def test_upsert_bookmark_merge_srs_preservation_and_replace(tmp_path: Path, monkeypatch) -> None:
    client, _ = _make_client(tmp_path, monkeypatch)

    # 1. Save prototype bookmark with context_surface + usage_note (omit reading -> auto-derived)
    res1 = client.put(
        "/api/study/bookmarks",
        json={
            "language": "ja",
            "surface": "申し分ない",
            "meaning": "无可挑剔，非常出色",
            "cue_text": "腕前は申し分ありませんね",
            "context_surface": "申し分ありません",
            "usage_note": "常见形式：申し分ない（原形）· 申し分のない（连体）· 申し分ありません（敬语）",
        },
    )
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["ok"] is True
    item1 = body1["item"]
    assert item1["key"] == "ja:申し分ない"
    assert item1["reading"] == "もうしぶんない"
    assert item1["context_surface"] == "申し分ありません"
    assert "申し分のない" in item1["usage_note"]

    # 2. Advance SRS state on the card
    rev = client.post("/api/study/bookmarks/review", json={"key": "ja:申し分ない", "rating": "good"})
    assert rev.status_code == 200
    assert rev.json()["srs_reps"] == 1
    assert rev.json()["srs_interval_days"] == 1.0

    # 3. Append AI note to the same prototype -> single card, SRS preserved, both notes present
    res2 = client.put(
        "/api/study/bookmarks",
        json={
            "language": "ja",
            "surface": "申し分ない",
            "append_note": "AI补充：常用于夸赞手艺或表现",
        },
    )
    assert res2.status_code == 200
    body2 = res2.json()
    assert len(body2["bookmarks"]) == 1
    item2 = body2["item"]
    assert item2["srs_reps"] == 1
    assert item2["srs_interval_days"] == 1.0
    assert item2["context_surface"] == "申し分ありません"
    assert "申し分のない" in item2["usage_note"]
    assert "AI补充：常用于夸赞手艺或表现" in item2["usage_note"]

    # Duplicate append should not duplicate text
    res2_dup = client.put(
        "/api/study/bookmarks",
        json={
            "language": "ja",
            "surface": "申し分ない",
            "append_note": "AI补充：常用于夸赞手艺或表现",
        },
    )
    assert res2_dup.status_code == 200
    assert res2_dup.json()["item"]["usage_note"].count("AI补充：常用于夸赞手艺或表现") == 1

    # 4. Explicit manual edit with replace_usage_note=True replaces cleanly
    res3 = client.put(
        "/api/study/bookmarks",
        json={
            "language": "ja",
            "surface": "申し分ない",
            "usage_note": "手动精简备注：无可挑剔（多用于赞美能力/品质）",
            "replace_usage_note": True,
        },
    )
    assert res3.status_code == 200
    item3 = res3.json()["item"]
    assert item3["usage_note"] == "手动精简备注：无可挑剔（多用于赞美能力/品质）"
    assert item3["srs_reps"] == 1


def test_sqlite_non_destructive_bookmark_migration_and_event_toggle(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "legacy.sqlite"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE bookmarks (
            key TEXT PRIMARY KEY,
            language TEXT NOT NULL,
            surface TEXT NOT NULL,
            reading TEXT NOT NULL DEFAULT '',
            meaning TEXT NOT NULL DEFAULT '',
            cue_text TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        INSERT INTO bookmarks (key, language, surface, reading, meaning, cue_text, created_at)
        VALUES ('ja:見つける', 'ja', '見つける', 'みつける', '找到', '夢を見つける', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    logger = StudyLogger(db_path=db_path)
    monkeypatch.setattr("app.api.study.study_logger", logger)
    app = FastAPI()
    app.include_router(study_router)
    client = TestClient(app)

    items = logger.list_bookmarks()
    assert len(items) == 1
    assert items[0].surface == "見つける"
    assert items[0].context_surface == ""
    assert items[0].usage_note == ""

    ev = client.post(
        "/api/study/events",
        json={
            "event_type": "bookmark_toggle",
            "language": "ja",
            "surface": "見つける",
            "context_surface": "見つけた",
            "usage_note": "剧中过去式：見つけた",
            "bookmarked": True,
        },
    )
    assert ev.status_code == 200
    bms = ev.json()["bookmarks"]
    assert len(bms) == 1
    assert bms[0]["context_surface"] == "見つけた"
    assert bms[0]["usage_note"] == "剧中过去式：見つけた"


def test_knowledge_note_append_accumulates_snippets(tmp_path: Path, monkeypatch) -> None:
    client, _ = _make_client(tmp_path, monkeypatch)

    r1 = client.post(
        "/api/study/notes",
        json={
            "language": "ja",
            "title": "〜てしまう / 〜ちゃう",
            "summary": "要点1：表示动作彻底完成，或带遗憾、不小心语气。",
            "cue_text": "全部食べちゃいました",
            "cue_translation": "全吃光了",
            "source_title": "EP01",
            "append": True,
        },
    )
    assert r1.status_code == 200

    r2 = client.post(
        "/api/study/notes",
        json={
            "language": "ja",
            "title": "〜てしまう / 〜ちゃう",
            "summary": "要点2：口语中「てしまう→ちゃう」「でしまう→じゃう」。",
            "cue_text": "忘れちゃった",
            "cue_translation": "不小心忘了",
            "source_title": "EP02",
            "append": True,
        },
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert "要点1" in d2["summary"]
    assert "要点2" in d2["summary"]
    assert len(d2["examples"]) == 2

    # Duplicate snippet with append=True is not appended twice
    r3 = client.post(
        "/api/study/notes",
        json={
            "language": "ja",
            "title": "〜てしまう / 〜ちゃう",
            "summary": "要点2：口语中「てしまう→ちゃう」「でしまう→じゃう」。",
            "append": True,
        },
    )
    assert r3.status_code == 200
    assert r3.json()["summary"].count("要点2") == 1

    # Case-insensitive English title matching with append=True
    e1 = client.post(
        "/api/study/notes",
        json={
            "language": "en",
            "title": "Take Care Of",
            "summary": "Snippet A: means to look after someone.",
            "append": True,
        },
    )
    assert e1.status_code == 200
    e2 = client.post(
        "/api/study/notes",
        json={
            "language": "en",
            "title": "take care of",
            "summary": "Snippet B: can also mean handling a task or problem.",
            "append": True,
        },
    )
    assert e2.status_code == 200
    assert "Snippet A" in e2.json()["summary"]
    assert "Snippet B" in e2.json()["summary"]
    assert len(client.get("/api/study/notes", params={"language": "en"}).json()) == 1
