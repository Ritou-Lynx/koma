from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.media import router as media_router
from app.api.sources import router as sources_router
from app.config import settings
from app.media.pipeline import MediaPipelineError, validate_supported_url
from app.schemas import Cue, EchoCacheV1
from app.session_store import SessionStore


def test_strict_whitelist_rejects_piracy_or_unapproved_domains() -> None:
    with pytest.raises(MediaPipelineError):
        validate_supported_url("https://pirate-movie-stream.example.com/vod/12345.html")
    with pytest.raises(MediaPipelineError):
        validate_supported_url("javascript:alert(1)")


def test_bilibili_multip_probe_bilingual_bcc_and_expired_archive_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    settings.ensure_dirs()
    temp_store = SessionStore(root_dir=tmp_path / "data")
    monkeypatch.setattr("app.api.sources.session_store", temp_store)
    monkeypatch.setattr("app.api.media.session_store", temp_store)
    monkeypatch.setattr("app.media.online_source.session_store", temp_store)
    monkeypatch.setattr("app.media.online_source._spawn_bilibili_archive_download", lambda *a, **kw: None)

    class FakeResp:
        def __init__(self, payload: Any, status_code: int = 200, text: str = "", url: str = "") -> None:
            self._payload = payload
            self.status_code = status_code
            self.text = text
            self.url = url

        def json(self) -> Any:
            return self._payload

    class FakeHttpxClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "FakeHttpxClient":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def get(self, url: str, params: dict[str, Any] | None = None) -> FakeResp:
            bvid = (params or {}).get("bvid", "")
            if "x/web-interface/view" in url:
                if bvid == "BV1dead00000":
                    return FakeResp({"code": 62002, "message": "稿件不可见"})
                return FakeResp(
                    {
                        "code": 0,
                        "data": {
                            "bvid": "BV1test12345",
                            "title": "日语听力合集",
                            "pages": [
                                {"page": 1, "cid": 1001, "part": "第一回 问候", "duration": 180},
                                {"page": 2, "cid": 1002, "part": "第二回 校园", "duration": 210},
                            ],
                        },
                    }
                )
            if "x/player/v2" in url:
                return FakeResp(
                    {
                        "code": 0,
                        "data": {
                            "subtitle": {
                                "subtitles": [
                                    {"lan": "ai-ja", "subtitle_url": "//aisubtitle.hdslb.com/ja.json"},
                                    {"lan": "ai-zh", "subtitle_url": "//aisubtitle.hdslb.com/zh.json"},
                                ]
                            }
                        },
                    }
                )
            if "ja.json" in url:
                return FakeResp(
                    {"body": [{"from": 1.0, "to": 3.5, "content": "郷に入っては郷に従え"}]}
                )
            if "zh.json" in url:
                return FakeResp(
                    {"body": [{"from": 1.05, "to": 3.5, "content": "入乡随俗"}]}
                )
            if "x/player/playurl" in url:
                return FakeResp(
                    {"code": 0, "data": {"durl": [{"url": "https://upos-sz.bilivideo.com/test.mp4"}]}}
                )
            return FakeResp({}, status_code=404)

    monkeypatch.setattr("app.media.online_source.httpx.Client", FakeHttpxClient)

    app = FastAPI()
    app.include_router(sources_router)
    app.include_router(media_router)
    client = TestClient(app)

    # 1. Probe multi-P link with ?p=2 -> must detect 2 episodes and auto-select index 1 (P2)
    probe_res = client.post(
        "/api/sources/url/probe",
        json={"url": "https://www.bilibili.com/video/BV1test12345?p=2"},
    )
    assert probe_res.status_code == 200
    p_body = probe_res.json()
    assert p_body["platform"] == "bilibili"
    assert p_body["is_collection"] is True
    assert p_body["selected_index"] == 1
    assert len(p_body["episodes"]) == 2
    assert p_body["episodes"][1]["cid"] == 1002

    # 2. Load episode P2 -> pairs ai-ja + ai-zh BCC tracks, marks 入[い], and saves .echo.cache.json
    load_res = client.post(
        "/api/sources/url",
        json={
            "url": p_body["episodes"][1]["url"],
            "bvid": "BV1test12345",
            "cid": 1002,
            "page": 2,
            "episode_title": "第二回 校园",
            "collection_title": "日语听力合集",
        },
    )
    assert load_res.status_code == 200
    l_body = load_res.json()
    assert l_body["session_id"] == "bili_BV1test12345_1002"
    assert l_body["media_url"] == "/api/media/bili_BV1test12345_1002"
    assert l_body["collection_title"] == "日语听力合集"
    assert len(l_body["siblings"]) == 2
    assert len(l_body["data"]["cues"]) == 1
    cue0 = l_body["data"]["cues"][0]
    assert cue0["text"] == "郷に入っては郷に従え"
    assert cue0["translation"] == "入乡随俗"
    assert any(t["surface"] == "入" and t["reading"] == "い" for t in cue0["tokens"])

    # 2b. Batch import endpoint & GET /api/sessions/{id} preserve siblings for TopBar episode switcher
    batch_res = client.post(
        "/api/sources/url/batch",
        json={
            "episodes": p_body["episodes"],
            "collection_title": "日语听力合集",
            "active_index": 0,
            "language": "ja",
        },
    )
    assert batch_res.status_code == 200
    b_body = batch_res.json()
    assert b_body["session_id"] == "bili_BV1test12345_1001"
    assert len(b_body["siblings"]) == 2

    sess_res = client.get("/api/sessions/bili_BV1test12345_1002")
    assert sess_res.status_code == 200
    assert len(sess_res.json()["siblings"]) == 2

    # 3. Simulate Bilibili video takedown (BV1dead00000) when local .echo.cache.json archive exists!
    dead_dir = tmp_path / "data" / "downloads" / "archived_show"
    dead_dir.mkdir(parents=True)
    dead_cache = dead_dir / "P01_存档_[BV1dead00000_9999].echo.cache.json"
    dead_cache.write_text(
        json.dumps(
            EchoCacheV1(
                language="ja",
                source_video="bilibili://BV1dead00000/9999",
                cues=[Cue(index=0, start_ms=0, end_ms=2000, text="残っている字幕")],
            ).model_dump(),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    exp_probe = client.post(
        "/api/sources/url/probe",
        json={"url": "https://www.bilibili.com/video/BV1dead00000"},
    )
    assert exp_probe.status_code == 200
    exp_body = exp_probe.json()
    assert exp_body["expired"] is True
    assert exp_body["episodes"][0]["cached"] is True


def test_youtube_snippet_normalization_and_zero_cue_not_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.media.online_source import _cache_has_cues, _normalize_yt_snippets

    clamped = _normalize_yt_snippets(
        [
            {"text": "Hello,\nworld!", "start": 1.0, "duration": 4.5},
            {"text": "Welcome to CS50P.", "start": 3.2, "duration": 2.0},
        ]
    )
    assert clamped == [
        (1000, 3200, "Hello, world!"),
        (3200, 5200, "Welcome to CS50P."),
    ]

    empty_cache = tmp_path / "empty.echo.cache.json"
    empty_cache.write_text(
        json.dumps(EchoCacheV1(language="en", cues=[]).model_dump()),
        encoding="utf-8",
    )
    assert _cache_has_cues(empty_cache) is False
