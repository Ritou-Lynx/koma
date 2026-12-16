from __future__ import annotations

import codecs
from pathlib import Path

import pytest

from app.cache.manager import (
    CacheManager,
    companion_cache_path,
    compute_line_hash,
    compute_subtitle_sha256,
    merge_preserved_cues,
)
from app.config import settings
from app.media.pipeline import (
    MediaPipelineError,
    align_subtitles,
    discover_companion_files,
    load_or_build_session,
    validate_supported_url,
)
from app.schemas import (
    AlignSubtitleRequest,
    Cue,
    EchoCacheV1,
    PhraseChunk,
    RubyToken,
)
from app.session_store import SessionStore
from app.subtitles.parser import (
    decode_subtitle_bytes,
    detect_language,
    parse_subtitle_content,
    parse_subtitle_file,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def test_ass_utf16le_denoising_and_bilingual_pairing(tmp_path: Path) -> None:
    r"""
    Verify:
    1) UTF-16 LE with BOM adaptive decoding
    2) Stripping inline {\pos(...)\fad(...)} tags & converting \h -> space
    3) Filtering Comment: lines, {\p1} vector drawing lines, Sign/OP styles (when main dialogue exists)
    4) Bilingual \N splitting in BOTH (JA top / ZH bottom) and (ZH top / JA bottom) orders
    5) Dual-Style (JP + CHS) timestamp merging within <=200ms tolerance
    6) Extracting Speaker from Dialogue Name field
    """
    ass_source = (FIXTURES_DIR / "sample_bilingual.ass").read_text(encoding="utf-8")
    utf16_ass_file = tmp_path / "EP01.jp_sc.ass"
    utf16_ass_file.write_bytes(codecs.BOM_UTF16_LE + ass_source.encode("utf-16-le"))

    cues, lang = parse_subtitle_file(utf16_ass_file)

    assert lang == "ja"
    # Comment, Sign_Top, {\p1} drawing, and OP-JP should all be filtered out;
    # the remaining 4 Dialogue lines merge into 3 clean bilingual Cues!
    assert len(cues) == 3

    # Cue 0: JA on top, ZH on bottom, {\pos...\fad...} stripped, \h converted to space
    assert cues[0].index == 0
    assert cues[0].start_ms == 6200
    assert cues[0].end_ms == 10400
    assert cues[0].speaker == "葵"
    assert cues[0].text == "雨上がりの空って、 なんだか少しだけ広く見えるね。"
    assert cues[0].translation == "雨停之后的天空，总觉得看起来更宽阔了一点呢。"
    assert r"{\pos" not in cues[0].text

    # Cue 1: ZH on top, JA on bottom -> still puts Japanese in `text` and Chinese in `translation`!
    assert cues[1].index == 1
    assert cues[1].speaker == "蓮"
    assert cues[1].text == "昨日の夜にまとめたノート、机の上に置いておいたよ。"
    assert cues[1].translation == "昨晚整理的笔记我已经放在桌子上了。"

    # Cue 2: Separate Style=JP (16.00-19.80) and Style=CHS (16.12-19.95, 120ms/150ms diff <= 200ms)
    assert cues[2].index == 2
    assert cues[2].start_ms == 16000
    assert cues[2].end_ms == 19800
    assert cues[2].speaker == "葵"
    assert cues[2].text == "せっかくここまで準備したんだから、最後までやり遂げよう。"
    assert cues[2].translation == "既然都准备到这一步了，就坚持到底吧。"


def test_ass_oped_only_fallback_not_emptied() -> None:
    """If an ASS file contains ONLY OP/ED styled lines, keep them instead of returning empty."""
    ass_oped_only = """[Script Info]
ScriptType: v4.00+

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:05.00,OP-JP,,0,0,0,,朝の光が窓辺を照らす
Dialogue: 0,0:00:01.05,0:00:05.05,OP-CHS,,0,0,0,,晨光照亮了窗边
"""
    cues, lang = parse_subtitle_content(ass_oped_only, ext=".ass")
    assert lang == "ja"
    assert len(cues) == 1
    assert cues[0].text == "朝の光が窓辺を照らす"
    assert cues[0].translation == "晨光照亮了窗边"


def test_encoding_fallbacks_gb18030_and_cp932() -> None:
    """Verify non-UTF-8 Shift_JIS/CP932 and GB18030 byte streams decode without mojibake."""
    ja_srt = "1\r\n00:00:01,000 --> 00:00:03,000\r\n今日は図書館で勉強しよう。\r\n"
    raw_sjis = ja_srt.encode("cp932")
    decoded_ja = decode_subtitle_bytes(raw_sjis)
    assert "今日は図書館で勉強しよう。" in decoded_ja

    bilingual_srt = (
        "1\n00:00:01,000 --> 00:00:04,000\n"
        "Every step counts when learning a language.\n"
        "学习语言时每一步都算数。\n"
    )
    raw_gb = bilingual_srt.encode("gb18030")
    decoded_gb = decode_subtitle_bytes(raw_gb)
    cues, lang = parse_subtitle_content(decoded_gb, ext=".srt")
    assert lang == "en"
    assert len(cues) == 1
    assert cues[0].text == "Every step counts when learning a language."
    assert cues[0].translation == "学习语言时每一步都算数。"


def test_echo_srt_preserves_kanji_only_dialogue_and_translation(tmp_path: Path) -> None:
    raw = "1\n00:00:01,000 --> 00:00:02,000\n御意。\n遵命。\n"
    companion = tmp_path / "example.echo.srt"
    companion.write_text(raw, encoding="utf-8")

    cues, language = parse_subtitle_file(companion)
    assert language == "ja"
    assert [(cue.text, cue.translation) for cue in cues] == [("御意。", "遵命。")]

    regular = tmp_path / "example.srt"
    regular.write_text(raw, encoding="utf-8")
    cues, _ = parse_subtitle_file(regular)
    assert [(cue.text, cue.translation) for cue in cues] == [("御意。遵命。", "")]


def test_srt_vtt_lrc_parsing_and_language_detection() -> None:
    # 1. SRT (English + Chinese in both EN-top and ZH-top orders)
    srt_cues, srt_lang = parse_subtitle_file(FIXTURES_DIR / "sample_english.srt")
    assert srt_lang == "en"
    assert len(srt_cues) == 2
    assert (
        srt_cues[0].text
        == "Let's go over the architecture notes before the afternoon meeting."
    )
    assert srt_cues[0].translation == "下午开会前我们先过一遍架构笔记吧。"
    assert (
        srt_cues[1].text
        == "Feel free to jump in whenever something doesn't add up."
    )
    assert srt_cues[1].translation == "如果你有任何疑问，随时打断我就好。"

    # 2. VTT (short MM:SS.mmm timestamps, <v Speaker>, inline <00:04.000> and <c.yellow> stripped)
    vtt_cues, vtt_lang = parse_subtitle_file(FIXTURES_DIR / "sample_study.vtt")
    assert vtt_lang == "ja"
    assert len(vtt_cues) == 2
    assert vtt_cues[0].start_ms == 2500
    assert vtt_cues[0].end_ms == 6100
    assert vtt_cues[0].speaker == "遥"
    assert vtt_cues[0].text == "朝のコーヒーがあると、仕事のリズムが整う気がする。"
    assert vtt_cues[0].translation == "早上有杯咖啡的话，总觉得工作节奏都能理顺了。"

    # 3. LRC ([offset:100] applied + dual-line same-timestamp bilingual lyrics paired)
    lrc_cues, lrc_lang = parse_subtitle_file(FIXTURES_DIR / "sample_lyrics.lrc")
    assert lrc_lang == "ja"
    assert len(lrc_cues) == 2
    assert lrc_cues[0].start_ms == 5100
    assert lrc_cues[0].end_ms == 10600
    assert lrc_cues[0].text == "窓を開ければ新しい季節の匂いがする"
    assert lrc_cues[0].translation == "推开窗户就能闻到新季节的气息"
    assert detect_language(lrc_cues) == "ja"
    assert detect_language(srt_cues) == "en"


def test_cache_v1_persistence_companion_and_cross_path_sha256_hit(tmp_path: Path) -> None:
    """
    Verify:
    1) Companion cache path resolution (<video_stem>.echo.cache.json)
    2) Saving EchoCacheV1 populates line_hash & subtitle_sha256 and indexes in SQLite
    3) Direct companion cache hit next to video
    4) Cross-directory / relocated video hits existing cache via SQLite subtitle_sha256 index
    5) Single-sentence edit preserves tokens & phrases of all unmodified cues via line_hash
    """
    cm = CacheManager(data_dir=tmp_path / "appdata")

    dir_a = tmp_path / "disk_d" / "anime"
    dir_a.mkdir(parents=True)
    video_a = dir_a / "Lesson01.mkv"
    video_a.write_bytes(b"fake-mkv-header")

    comp_path = companion_cache_path(str(video_a))
    assert comp_path == dir_a / "Lesson01.echo.cache.json"

    cues = [
        Cue(
            index=0,
            start_ms=1000,
            end_ms=4000,
            text="せっかく見つけた目標だから、途中で投げ出すわけにはいかない。",
            translation="既然是好不容易找到的目标，绝不能半途而废。",
            tokens=[
                RubyToken(surface="せっかく", reading=""),
                RubyToken(surface="見", reading="み"),
                RubyToken(surface="つけた", reading=""),
            ],
            phrases=[
                PhraseChunk(
                    surface="投げ出すわけにはいかない",
                    char_start=17,
                    char_end=29,
                    reading="なげだすわけにはいかない",
                    meaning_zh="绝不能半途放弃",
                    note="〜わけにはいかない：受情理或信念约束不能做某事",
                )
            ],
        ),
        Cue(
            index=1,
            start_ms=5000,
            end_ms=8000,
            text="まずは今日の課題を一つずつ片付けよう。",
            translation="先把今天的课题一个个解决掉吧。",
            tokens=[RubyToken(surface="今日", reading="きょう")],
            phrases=[
                PhraseChunk(
                    surface="一つずつ片付けよう",
                    char_start=9,
                    char_end=18,
                    reading="ひとつずつかたづけよう",
                    meaning_zh="一个个收拾解决吧",
                    note="ずつ：表示等量逐一进行",
                )
            ],
        ),
    ]

    sub_sha = compute_subtitle_sha256(cues, "ja")
    cache_obj = EchoCacheV1(
        language="ja",
        source_video="Lesson01.mkv",
        source_subtitle="Lesson01.ass",
        subtitle_sha256=sub_sha,
        cues=cues,
    )

    saved_fp = cm.save(cache_obj, target_path=comp_path)
    assert saved_fp == comp_path.resolve()
    assert saved_fp.exists()
    assert all(c.line_hash == compute_line_hash("ja", c.text) for c in cache_obj.cues)

    # 1. Companion discovery next to video_a
    hit_companion, hit_fp = cm.find_cached(video_path=str(video_a))
    assert hit_companion is not None
    assert hit_fp == saved_fp
    assert len(hit_companion.cues[0].phrases) == 1

    # 2. Simulate user opening another copy of the video in another folder without companion file:
    #    SQLite subtitle_sha256 index should still hit the saved cache!
    dir_b = tmp_path / "disk_e" / "relocated"
    dir_b.mkdir(parents=True)
    video_b = dir_b / "Lesson01_moved.mkv"
    video_b.write_bytes(b"fake-mkv-header")

    hit_indexed, indexed_fp = cm.find_cached(
        video_path=str(video_b), subtitle_sha256=sub_sha
    )
    assert hit_indexed is not None
    assert indexed_fp == saved_fp
    assert hit_indexed.subtitle_sha256 == sub_sha

    # 3. Modify ONLY cue[1].text; cue[0] must preserve its enriched tokens & phrases via line_hash!
    edited_cues = [
        Cue(
            index=0,
            start_ms=1000,
            end_ms=4000,
            text="せっかく見つけた目標だから、途中で投げ出すわけにはいかない。",
            translation="既然是好不容易找到的目标，绝不能半途而废。",
        ),
        Cue(
            index=1,
            start_ms=5000,
            end_ms=8200,
            text="まずは明日の準備から始めようか。",
            translation="先从明天的准备开始吧。",
        ),
    ]
    merged, reused_count = merge_preserved_cues(hit_companion, edited_cues)
    assert reused_count == 1
    assert len(merged[0].phrases) == 1
    assert merged[0].phrases[0].surface == "投げ出すわけにはいかない"
    assert len(merged[0].tokens) == 3
    assert merged[1].phrases == []
    assert merged[1].line_hash == compute_line_hash("ja", "まずは明日の準備から始めようか。")


def test_pipeline_companion_discovery_align_and_url_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify companion discovery, manual/noop subtitle alignment without touching source file, and URL check."""
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    settings.ensure_dirs()
    monkeypatch.setattr(
        "app.media.pipeline.session_store", SessionStore(root_dir=tmp_path / "data")
    )

    ep_dir = tmp_path / "episodes"
    ep_dir.mkdir(parents=True)
    video_fp = ep_dir / "StudyEp01.mp4"
    video_fp.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")

    sub_fp = ep_dir / "StudyEp01.jp_sc.srt"
    orig_srt = (
        "1\n00:00:02,000 --> 00:00:05,000\n"
        "新しい習慣を身につけるには時間がかかる。\n"
        "养成新习惯需要时间。\n"
    )
    sub_fp.write_text(orig_srt, encoding="utf-8")

    subs, cache_fp = discover_companion_files(video_fp)
    assert len(subs) == 1
    assert subs[0] == sub_fp.resolve()
    assert cache_fp is None

    # First load -> parses subtitle and creates companion .echo.cache.json (cache_hit=False)
    res1 = load_or_build_session(video_path=str(video_fp))
    assert res1.cache_hit is False
    assert len(res1.data.cues) == 1
    assert (ep_dir / "StudyEp01.echo.cache.json").exists()

    # Second load -> hits companion cache directly (cache_hit=True)
    res2 = load_or_build_session(video_path=str(video_fp))
    assert res2.cache_hit is True
    assert res2.session_id == res1.session_id

    # Manual offset alignment (+1500ms) -> never alters original sub_fp on disk!
    aligned = align_subtitles(
        AlignSubtitleRequest(
            session_id=res1.session_id,
            manual_offset_ms=1500,
        )
    )
    assert aligned.method == "manual_offset"
    assert aligned.time_offset_ms == 1500
    assert aligned.data.cues[0].start_ms == 3500
    assert sub_fp.read_text(encoding="utf-8") == orig_srt

    # Missing ffsubsync fallback test
    monkeypatch.setattr(
        settings,
        "binaries",
        lambda: {
            "ffmpeg": None,
            "ffprobe": None,
            "ffsubsync": None,
            "yt_dlp": None,
        },
    )
    noop_aligned = align_subtitles(
        AlignSubtitleRequest(session_id=res1.session_id, auto_align=True)
    )
    assert noop_aligned.method == "noop_missing_ffsubsync"
    assert noop_aligned.time_offset_ms == 0

    # URL validation
    assert (
        validate_supported_url("https://www.bilibili.com/video/BV1xx411c7mD")
        == "https://www.bilibili.com/video/BV1xx411c7mD"
    )
    assert validate_supported_url("https://youtu.be/dQw4w9WgXcQ") == "https://youtu.be/dQw4w9WgXcQ"
    with pytest.raises(MediaPipelineError):
        validate_supported_url("https://example.com/video.mp4")


def test_media_http_range_streaming(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify HTTP 206 Partial Content Range streaming for desktop & Safari seeking."""
    fastapi = pytest.importorskip("fastapi")
    testclient = pytest.importorskip("fastapi.testclient")

    from app.api.media import router as media_router
    from app.api.sources import router as sources_router

    temp_store = SessionStore(root_dir=tmp_path / "data")
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr("app.media.pipeline.session_store", temp_store)
    monkeypatch.setattr("app.api.sources.session_store", temp_store)
    monkeypatch.setattr("app.api.media.session_store", temp_store)

    video_bytes = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" * 100  # 3600 bytes
    video_fp = tmp_path / "RangeDemo.mp4"
    video_fp.write_bytes(video_bytes)
    sub_fp = tmp_path / "RangeDemo.srt"
    sub_fp.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nTesting range requests.\n测试分段字节流。\n",
        encoding="utf-8",
    )

    app = fastapi.FastAPI()
    app.include_router(sources_router)
    app.include_router(media_router)
    client = testclient.TestClient(app)

    load_resp = client.post(
        "/api/sessions/load",
        json={"video_path": str(video_fp), "subtitle_path": str(sub_fp)},
    )
    assert load_resp.status_code == 200
    sess_id = load_resp.json()["session_id"]

    # Safari initial probe: Range: bytes=0-1
    r_probe = client.get(f"/api/media/{sess_id}", headers={"Range": "bytes=0-1"})
    assert r_probe.status_code == 206
    assert r_probe.headers["accept-ranges"] == "bytes"
    assert r_probe.headers["content-range"] == f"bytes 0-1/{len(video_bytes)}"
    assert r_probe.headers["content-length"] == "2"
    assert r_probe.content == b"01"

    # Mid-stream seek: Range: bytes=10-25
    r_mid = client.get(f"/api/media/{sess_id}", headers={"Range": "bytes=10-25"})
    assert r_mid.status_code == 206
    assert r_mid.headers["content-range"] == f"bytes 10-25/{len(video_bytes)}"
    assert r_mid.content == video_bytes[10:26]

    # Out-of-bounds range -> 416
    r_416 = client.get(f"/api/media/{sess_id}", headers={"Range": "bytes=999999-1000000"})
    assert r_416.status_code == 416

    # Verify /api/sessions list and /api/subtitles/upload binding + manual offset
    r_list = client.get("/api/sessions")
    assert r_list.status_code == 200
    assert any(item["session_id"] == sess_id for item in r_list.json()["recent_sessions"])

    ext_sub_bytes = (
        "1\n00:00:02,000 --> 00:00:05,000\n"
        "Updated subtitle line via upload.\n通过上传更新的字幕行。\n"
    ).encode("utf-8")
    r_sub_up = client.post(
        "/api/subtitles/upload",
        data={"session_id": sess_id, "auto_align": "false", "manual_offset_ms": "500"},
        files={"subtitle_file": ("updated.srt", ext_sub_bytes, "text/plain")},
    )
    assert r_sub_up.status_code == 200
    sub_up_payload = r_sub_up.json()
    assert sub_up_payload["session_id"] == sess_id
    assert sub_up_payload["time_offset_ms"] == 500
    assert sub_up_payload["data"]["cues"][0]["start_ms"] == 2500
    assert sub_up_payload["data"]["cues"][0]["text"] == "Updated subtitle line via upload."

