from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.study import router as study_router
from app.study.logger import StudyLogger


def test_bookmark_srs_forgetting_curve_and_ja_phonetics_backfill(
    tmp_path: Path, monkeypatch
) -> None:
    temp_logger = StudyLogger(db_path=tmp_path / "study.sqlite")
    monkeypatch.setattr("app.api.study.study_logger", temp_logger)

    # 1. Save a Japanese bookmark WITHOUT reading -> list_bookmarks auto-backfills hiragana + romaji!
    temp_logger.toggle_bookmark(
        language="ja",
        surface="巻き返し",
        reading="",
        meaning="卷土重来；反超",
        cue_text="チャンピオン 巻き返しになるか",
        bookmarked=True,
    )
    items = temp_logger.list_bookmarks()
    assert len(items) == 1
    bm = items[0]
    assert bm.reading == "まきかえし"
    assert bm.romaji == "makikaeshi"
    assert bm.srs_reps == 0
    assert bm.next_review_at == ""

    app = FastAPI()
    app.include_router(study_router)
    client = TestClient(app)

    # 2. Right swipe (good): 0 -> 1d -> 3d -> 7d -> ~18d
    r1 = client.post("/api/study/bookmarks/review", json={"key": bm.key, "rating": "good"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["srs_reps"] == 1
    assert d1["srs_interval_days"] == 1.0
    assert datetime.fromisoformat(d1["next_review_at"]) > datetime.now(timezone.utc)

    r2 = client.post("/api/study/bookmarks/review", json={"key": bm.key, "rating": "good"}).json()
    assert r2["srs_reps"] == 2
    assert r2["srs_interval_days"] == 3.0

    r3 = client.post("/api/study/bookmarks/review", json={"key": bm.key, "rating": "good"}).json()
    assert r3["srs_reps"] == 3
    assert r3["srs_interval_days"] == 7.0

    # 3. Down swipe (hard): keeps reps at 3, scales interval * 1.2 (8.4d), lowers ease
    r_hard = client.post("/api/study/bookmarks/review", json={"key": bm.key, "rating": "hard"}).json()
    assert r_hard["srs_reps"] == 3
    assert r_hard["srs_interval_days"] == 8.4
    assert r_hard["srs_ease"] < r3["srs_ease"]

    # 4. Left swipe (again): resets reps -> 0, interval -> 0.0 (re-queued within 10m)
    r_again = client.post("/api/study/bookmarks/review", json={"key": bm.key, "rating": "again"}).json()
    assert r_again["srs_reps"] == 0
    assert r_again["srs_interval_days"] == 0.0
