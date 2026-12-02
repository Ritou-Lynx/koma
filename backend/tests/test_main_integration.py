from __future__ import annotations

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.session_store import SessionStore
import app.api.sources as sources_api
import app.api.ai as ai_api


def test_full_app_health_and_end_to_end_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolated_data = tmp_path / ".data"
    isolated_data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "data_dir", isolated_data)
    isolated_store = SessionStore(root_dir=isolated_data)
    monkeypatch.setattr(sources_api, "session_store", isolated_store)
    monkeypatch.setattr(ai_api, "session_store", isolated_store)

    client = TestClient(app)

    # 1. Health endpoint
    health = client.get("/api/health")
    assert health.status_code == 200
    h_json = health.json()
    assert h_json["status"] == "ok"
    assert h_json["tools"]["sudachipy"] is True

    # 2. Load subtitle into session & verify companion .echo.cache.json creation
    sub_file = tmp_path / "ep01.srt"
    sub_file.write_text(
        "1\n00:00:01,000 --> 00:00:04,500\nせっかく見つけた夢だから、ここで諦めるわけにはいかない。\n既然是好不容易找到的梦想，绝不能在这里放弃。\n",
        encoding="utf-8",
    )

    res1 = client.post(
        "/api/sessions/load",
        json={"subtitle_path": str(sub_file), "language": "ja"},
    )
    assert res1.status_code == 200
    s1 = res1.json()
    assert s1["cache_hit"] is False
    assert len(s1["data"]["cues"]) == 1
    cue0 = s1["data"]["cues"][0]
    assert "".join(t["surface"] for t in cue0["tokens"]) == cue0["text"]
    assert any(p["surface"].endswith("わけにはいかない") for p in cue0["phrases"])

    # 3. Reload same subtitle -> 100% cache hit, 0 recomputation
    res2 = client.post(
        "/api/sessions/load",
        json={"subtitle_path": str(sub_file)},
    )
    assert res2.status_code == 200
    assert res2.json()["cache_hit"] is True

    # 4. Word lookup endpoint
    lookup_res = client.post(
        "/api/lookup/word",
        json={
            "session_id": s1["session_id"],
            "language": "ja",
            "cue_index": 0,
            "cue_text": cue0["text"],
            "cue_translation": cue0["translation"],
            "surface": "見つけた",
            "char_start": 4,
            "char_end": 8,
            "include_context": False,
        },
    )
    assert lookup_res.status_code == 200
    w_json = lookup_res.json()
    assert w_json["lemma"] == "見つける"
    assert w_json["reading"] == "みつけた"
    assert len(w_json["dict_meanings"]) >= 1

    # 5. External prebaked companion cache (like E:\剧库\樱兰高校男公关部\EP22.echo.cache.json)
    #    must be loaded directly with 0 re-parse and NEVER overwritten even when raw .ass sits beside it!
    show_dir = tmp_path / "樱兰高校男公关部"
    show_dir.mkdir(parents=True, exist_ok=True)
    vid_fp = show_dir / "EP22.mp4"
    vid_fp.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    raw_ass = show_dir / "EP22.ass"
    raw_ass.write_text("[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,違う字幕\n", encoding="utf-8")
    prebaked_fp = show_dir / "EP22.echo.cache.json"
    prebaked_raw = """{
  "schema_version": "1.0",
  "language": "ja",
  "source_video": "EP22.mp4",
  "source_subtitle": "EP22.ass",
  "subtitle_sha256": "external_raw_file_sha256_not_cue_sha",
  "time_offset_ms": 0,
  "generated_by": "prebake-agent-v1",
  "cues": [
    {
      "index": 0,
      "start_ms": 1200,
      "end_ms": 3800,
      "text": "せっかく見つけた居場所なんだから。",
      "translation": null,
      "tokens": [
        { "surface": "せっかく", "reading": null },
        { "surface": "見", "reading": "み" },
        { "surface": "つけた", "reading": "" },
        { "surface": "居場所", "reading": "いばしょ" },
        { "surface": "なんだから。", "reading": "" }
      ],
      "phrases": [
        {
          "surface": "なんだから",
          "char_start": 11,
          "char_end": 16,
          "reading": "なんだから",
          "meaning_zh": "正因为是……呀（强调众所周知的理由）",
          "note": "口语强调原因"
        }
      ]
    }
  ]
}"""
    prebaked_fp.write_text(prebaked_raw, encoding="utf-8")

    monkeypatch.setattr(settings, "media_root", tmp_path)
    sessions_list = client.get("/api/sessions").json()
    ouran_items = [m for m in sessions_list["media_library"] if "樱兰高校男公关部" in m["name"]]
    assert len(ouran_items) == 1
    assert ouran_items[0]["has_cache"] is True

    load_prebaked = client.post(
        "/api/sessions/load",
        json={"video_path": str(vid_fp)},
    )
    assert load_prebaked.status_code == 200
    pb_json = load_prebaked.json()
    assert pb_json["cache_hit"] is True
    assert pb_json["enriched"] is True
    assert "樱兰高校男公关部" in pb_json["title"]
    assert pb_json["data"]["generated_by"] == "prebake-agent-v1"
    assert pb_json["data"]["cues"][0]["phrases"][0]["surface"] == "なんだから"
    # Verify original prebaked file on disk was NOT overwritten
    assert prebaked_fp.read_text(encoding="utf-8") == prebaked_raw
