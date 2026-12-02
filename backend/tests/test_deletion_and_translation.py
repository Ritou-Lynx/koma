from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.ai import router as ai_router_api
from app.api.sources import router as sources_router
from app.config import settings
from app.schemas import Cue, EchoCacheV1, OnlineEpisodeItem
from app.session_store import SessionRecord, SessionStore
from app.study.logger import StudyLogger


def test_safe_layered_session_deletion_and_monolingual_translation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "app_data"
    ext_library = tmp_path / "external_library"
    data_dir.mkdir(parents=True)
    ext_library.mkdir(parents=True)

    monkeypatch.setattr(settings, "data_dir", data_dir)
    settings.ensure_dirs()

    temp_store = SessionStore(root_dir=data_dir)
    temp_study = StudyLogger(db_path=data_dir / "study.sqlite")
    monkeypatch.setattr("app.api.sources.session_store", temp_store)
    monkeypatch.setattr("app.api.ai.session_store", temp_store)
    monkeypatch.setattr("app.media.online_source.session_store", temp_store)

    # 1. Record a bookmark in study.sqlite -> must NEVER be deleted when source is deleted!
    temp_study.toggle_bookmark(
        language="en",
        surface="variables",
        meaning="变量",
        cue_text="Functions and variables",
        bookmarked=True,
    )

    # 2. Local external library episode -> deleting session MUST preserve video, subtitle & companion cache
    ext_vid = ext_library / "EP01.mp4"
    ext_cache = ext_library / "EP01.echo.cache.json"
    ext_vid.write_bytes(b"0" * 4096)
    ext_cache.write_text(
        json.dumps(
            EchoCacheV1(
                language="ja",
                source_video="EP01.mp4",
                cues=[Cue(index=0, start_ms=0, end_ms=1000, text="テスト")],
            ).model_dump()
        ),
        encoding="utf-8",
    )
    temp_store.upsert(
        SessionRecord(
            session_id="local_ep01",
            title="樱兰高校 · EP01",
            episode="EP01",
            language="ja",
            source_kind="local",
            video_path=str(ext_vid),
            subtitle_path=None,
            cache_path=str(ext_cache),
            cache_hit=True,
            enriched=True,
            data=EchoCacheV1(
                language="ja",
                source_video="EP01.mp4",
                cues=[Cue(index=0, start_ms=0, end_ms=1000, text="テスト")],
            ),
        )
    )

    # 3. Online Bilibili collection with 2 downloaded episodes inside backend/.data/downloads/
    bili_dir = data_dir / "downloads" / "终极蜘蛛侠"
    bili_dir.mkdir(parents=True)
    (bili_dir / "collection.json").write_text(
        json.dumps(
            {
                "collection_title": "终极蜘蛛侠",
                "platform": "bilibili",
                "episodes": [
                    OnlineEpisodeItem(
                        index=1,
                        item_key="BV1spidey00_101",
                        title="E01",
                        url="https://www.bilibili.com/video/BV1spidey00?p=1",
                        bvid="BV1spidey00",
                        cid=101,
                        page=1,
                    ).model_dump(),
                    OnlineEpisodeItem(
                        index=2,
                        item_key="BV1spidey00_102",
                        title="E02",
                        url="https://www.bilibili.com/video/BV1spidey00?p=2",
                        bvid="BV1spidey00",
                        cid=102,
                        page=2,
                    ).model_dump(),
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    mp4_1 = bili_dir / "P01_E01_[BV1spidey00_101].mp4"
    mp4_2 = bili_dir / "P02_E02_[BV1spidey00_102].mp4"
    mp4_1.write_bytes(b"v" * 8192)
    mp4_2.write_bytes(b"v" * 8192)

    for cid, mp4_fp in ((101, mp4_1), (102, mp4_2)):
        temp_store.upsert(
            SessionRecord(
                session_id=f"bili_BV1spidey00_{cid}",
                title=f"终极蜘蛛侠 · E0{cid - 100}",
                episode=f"P{cid - 100}",
                language="en",
                source_kind="remote",
                video_path=str(mp4_fp),
                subtitle_path=None,
                cache_path=str(mp4_fp.with_suffix(".echo.cache.json")),
                cache_hit=False,
                enriched=False,
                data=EchoCacheV1(
                    language="en",
                    source_video=f"bilibili://BV1spidey00/{cid}",
                    cues=[],
                ),
            )
        )

    app = FastAPI()
    app.include_router(sources_router)
    app.include_router(ai_router_api)
    client = TestClient(app)

    # Delete local session -> removes session JSON ONLY, external files strictly untouched!
    del_local = client.delete("/api/sessions/local_ep01?scope=single")
    assert del_local.status_code == 200
    assert del_local.json()["freed_bytes"] == 0
    assert ext_vid.exists()
    assert ext_cache.exists()
    assert temp_store.get("local_ep01") is None

    # Delete online collection -> cleans both episodes + downloads/终极蜘蛛侠 folder, keeps bookmarks!
    del_col = client.delete("/api/sessions/bili_BV1spidey00_101?scope=collection")
    assert del_col.status_code == 200
    body_col = del_col.json()
    assert set(body_col["deleted_session_ids"]) == {
        "bili_BV1spidey00_101",
        "bili_BV1spidey00_102",
    }
    assert body_col["freed_bytes"] >= 16384
    assert not bili_dir.exists()
    assert len(temp_study.list_bookmarks()) == 1

    # 4. Monolingual English CC session -> POST /api/sessions/{id}/translate fills Chinese translations
    yt_cache = data_dir / "downloads" / "YouTube" / "cs50p.echo.cache.json"
    yt_cache.parent.mkdir(parents=True, exist_ok=True)
    mono_data = EchoCacheV1(
        language="en",
        source_video="youtube:JP7ITIXGpHk",
        cues=[
            Cue(index=0, start_ms=0, end_ms=2000, text="Hello, world!", translation=""),
            Cue(index=1, start_ms=2000, end_ms=4500, text="Welcome to CS50P.", translation=""),
        ],
    )
    temp_store.upsert(
        SessionRecord(
            session_id="yt_JP7ITIXGpHk",
            title="CS50P Lecture 0",
            episode="",
            language="en",
            source_kind="remote",
            video_path=None,
            subtitle_path=None,
            cache_path=str(yt_cache),
            cache_hit=False,
            enriched=False,
            data=mono_data,
        )
    )

    async def fake_complete(*args, **kwargs):
        return (
            json.dumps(
                {
                    "items": [
                        {"index": 0, "zh": "你好，世界！"},
                        {"index": 1, "zh": "欢迎来到 CS50P。"},
                    ]
                },
                ensure_ascii=False,
            ),
            "openai_compat",
        )

    monkeypatch.setattr("app.ai.calibrator.ai_router.complete", fake_complete)
    tr_res = client.post("/api/sessions/yt_JP7ITIXGpHk/translate")
    assert tr_res.status_code == 200
    tr_body = tr_res.json()
    assert tr_body["translated_cues"] == 2
    assert tr_body["data"]["cues"][0]["translation"] == "你好，世界！"
    assert tr_body["data"]["cues"][1]["translation"] == "欢迎来到 CS50P。"
    assert yt_cache.exists()


def test_transcribe_video_cpu_fallback_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from app.media.pipeline import _WHISPER_MODEL_CACHE, _can_use_whisper_cuda, transcribe_video
    from app.schemas import TranscribeRequest

    _WHISPER_MODEL_CACHE.clear()
    # Verify _can_use_whisper_cuda runs cleanly without NameError
    assert isinstance(_can_use_whisper_cuda(), bool)

    fake_video = tmp_path / "sample.mp4"
    fake_video.write_bytes(b"0" * 4096)

    class FakeWhisperModel:
        def __init__(self, model_name: str, device: str = "cpu", **kwargs) -> None:
            self.device = device

        def transcribe(self, path: str, **kwargs):
            segs = [
                SimpleNamespace(start=0.5, end=2.2, text=" With great power comes great responsibility. "),
            ]
            return iter(segs), SimpleNamespace(language="en")

    import faster_whisper

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisperModel)
    res = transcribe_video(
        TranscribeRequest(video_path=str(fake_video), language="en")
    )
    assert res.cue_count == 1
    assert res.data.cues[0].text == "With great power comes great responsibility."

