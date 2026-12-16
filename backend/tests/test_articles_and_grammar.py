from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.study.logger import study_logger


def test_article_ingest_and_active_context(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    settings.ensure_dirs()
    monkeypatch.setattr(study_logger, "_explicit_db_path", tmp_path / "study.sqlite")

    client = TestClient(app)

    # 1. Create an English authentic article session
    res = client.post(
        "/api/articles",
        json={
            "title": "Why Voice AI Needs Sub-Second Turn Taking",
            "content": (
                "Voice interfaces break down when latency exceeds human turn-taking norms. "
                "Even though transcripts look fine on paper, users feel at odds with slow pauses.\n\n"
                "After all, natural conversation relies on subtle backchannels."
            ),
            "source_url": "https://example.com/voice-ai",
            "category": "今日精选",
        },
    )
    assert res.status_code == 200
    detail = res.json()
    assert detail["source_kind"] == "article"
    assert detail["data"]["language"] == "en"
    assert len(detail["data"]["cues"]) == 3
    # Paragraph grouping tags preserved
    assert detail["data"]["cues"][0]["speaker"] == "P1"
    assert detail["data"]["cues"][2]["speaker"] == "P2"
    # Heuristic English phrases extracted ("Even though", "After all")
    all_phrases = [p["surface"].lower() for c in detail["data"]["cues"] for p in c["phrases"]]
    assert "even though" in all_phrases
    assert "after all" in all_phrases

    # 2. Drop a standalone markdown file into .data/articles/ (simulating Codex daily drop)
    dropped = tmp_path / "articles" / "daily_ja.md"
    dropped.write_text(
        "---\ntitle: 諦めない理由\nlanguage: ja\n---\n\nせっかく見つけた夢だから、ここで諦めるわけにはいかない。",
        encoding="utf-8",
    )
    list_res = client.get("/api/articles")
    assert list_res.status_code == 200
    titles = [item["title"] for item in list_res.json()]
    assert "Why Voice AI Needs Sub-Second Turn Taking" in titles
    assert "諦めない理由" in titles

    # 3. Verify active-context endpoint exposes current reading text for Sesame / MCP
    ctx_res = client.get("/api/study/active-context")
    assert ctx_res.status_code == 200
    ctx = ctx_res.json()
    assert ctx["active_session"]["title"] == "Why Voice AI Needs Sub-Second Turn Taking"
    assert "Voice interfaces break down" in ctx["sesame_guide_prompt"]


def test_grammar_clusters_progress_and_feishu_inbox_bridge(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    grammar_dir = tmp_path / "grammar"
    (grammar_dir / "clusters").mkdir(parents=True, exist_ok=True)
    feishu_study = tmp_path / "feishu-study"
    (feishu_study / "inbox").mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(settings, "grammar_dir", grammar_dir)
    monkeypatch.setattr(settings, "feishu_study_dir", str(feishu_study))
    monkeypatch.setattr(study_logger, "_explicit_db_path", tmp_path / "study.sqlite")

    # Write a Codex-extracted Blue Book cluster following bluebook-clusters-v1 contract
    (grammar_dir / "clusters" / "n2-wake-cluster.md").write_text(
        "| 语法 | 含义 |\n| :--- | :--- |\n| **〜わけだ** | 难怪；合乎逻辑的结论 |\n| **〜わけではない** | 并非全部如此 |\n",
        encoding="utf-8",
    )
    (grammar_dir / "index.json").write_text(
        json.dumps(
            {
                "format": "bluebook-clusters-v1",
                "clusters": [
                    {
                        "cluster_id": "n2-wake-cluster",
                        "level": "N2",
                        "category": "近义辨析簇",
                        "title": "わけ系四大核心辨析：わけだ · わけではない · わけがない · わけにはいかない",
                        "summary": "从客观推论、部分否定到情理底线的一次性区分。",
                        "file": "clusters/n2-wake-cluster.md",
                        "patterns": ["わけにはいかない", "わけではない"],
                        "sub_items": [
                            {
                                "id": "wake-niwa-ikanai-vs-nai-wake",
                                "label": "〜わけにはいかない（不能做）vs 〜ないわけにはいかない（不能不做）双重否定",
                                "is_exception": True,
                            }
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    client = TestClient(app)

    # Seed clusters + imported Blue Book cluster should both appear
    clusters_res = client.get("/api/grammar/clusters")
    assert clusters_res.status_code == 200
    cids = {c["cluster_id"] for c in clusters_res.json()}
    assert "n2-wake-cluster" in cids
    assert "n4-voice-system-matrix" in cids
    assert "n4-honorific-prefix-matrix" in cids

    # Save personal weak sub-items & set as today's focus + write to Feishu inbox
    upd_res = client.put(
        "/api/grammar/clusters/n4-voice-system-matrix/progress",
        json={
            "mastery": "模糊",
            "weak_sub_items": ["su-ending-no-contraction"],
            "note": "話す变成話させられる老忘不约音",
            "set_as_today_focus": True,
            "write_to_inbox": True,
        },
    )
    assert upd_res.status_code == 200
    upd_body = upd_res.json()
    assert upd_body["mastery"] == "模糊"
    assert upd_body["weak_sub_items"] == ["su-ending-no-contraction"]
    assert "| 分类 |" in upd_body["markdown_body"]

    inbox_files = list((feishu_study / "inbox").glob("*-echo.md"))
    assert len(inbox_files) == 1
    inbox_text = inbox_files[0].read_text(encoding="utf-8")
    assert inbox_text.startswith("【学习结果】")
    assert "使役被动" in inbox_text
    assert "不约音" in inbox_text


def test_relookup_resets_reviewed_bookmark_to_due(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(study_logger, "_explicit_db_path", tmp_path / "study.sqlite")

    client = TestClient(app)
    # Create & review a bookmark so srs_reps >= 1 and next_review_at is in the future
    up = client.put(
        "/api/study/bookmarks",
        json={
            "language": "en",
            "surface": "nuance",
            "meaning": "微妙差异",
            "cue_text": "Every nuance matters.",
        },
    )
    assert up.status_code == 200
    rev = client.post(
        "/api/study/bookmarks/review",
        json={"key": "en:nuance", "rating": "good"},
    )
    assert rev.status_code == 200
    assert rev.json()["srs_reps"] >= 1

    # Looking up the same word again in ReadingPanel signals forgotten/fuzzy -> srs_reps resets to 0
    lk = client.post(
        "/api/lookup/word",
        json={
            "language": "en",
            "cue_index": 0,
            "cue_text": "Capturing vocal nuance is hard.",
            "surface": "nuance",
            "char_start": 16,
            "char_end": 22,
            "include_context": False,
            "record_event": True,
        },
    )
    assert lk.status_code == 200
    bms = client.get("/api/study/bookmarks").json()
    target = next(b for b in bms if b["key"] == "en:nuance")
    assert target["srs_reps"] == 0


def test_english_article_curator_parsing_and_scoring() -> None:
    from app.media.article_curator import (
        html_to_clean_paragraphs,
        parse_feed_xml,
        score_candidate_article,
        slice_coherent_excerpt,
    )

    sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <item>
          <title>Designing Realtime Voice Agents Without Awkward Latency</title>
          <link>https://example.com/voice-agents</link>
          <description><![CDATA[
            <p>Building a natural conversational voice interface requires far more than stitching speech recognition onto a text model. When turn-taking latency crosses five hundred milliseconds, human listeners immediately sense artificial friction and start speaking over the assistant.</p>
            <p>Product teams evaluating realtime audio models must measure interruption handling, prosody nuance, and emotional grounding across realistic noisy environments rather than relying solely on static word error rate benchmarks.</p>
            <p>Subscribe to our newsletter for daily updates and privacy policy details.</p>
          ]]></description>
        </item>
      </channel>
    </rss>"""

    entries = parse_feed_xml(sample_rss, source_name="Voice Blog")
    assert len(entries) == 1
    assert entries[0]["title"] == "Designing Realtime Voice Agents Without Awkward Latency"

    paras = html_to_clean_paragraphs(entries[0]["raw_html"])
    # Newsletter/privacy boilerplate paragraph is automatically stripped
    assert len(paras) == 2
    excerpt = slice_coherent_excerpt(paras, min_words=40, target_words=120, max_words=250)
    assert excerpt is not None
    assert "Subscribe to our newsletter" not in excerpt

    sc_high = score_candidate_article(
        entries[0]["title"],
        excerpt,
        keywords=["voice", "latency", "product", "evaluation"],
        bookmarked_en_words={"nuance", "friction"},
    )
    sc_low = score_candidate_article(
        "Quarterly Corn Harvest Report",
        excerpt,
        keywords=["voice", "latency"],
        bookmarked_en_words=set(),
    )
    assert sc_high > sc_low + 5.0


def test_bluebook_cluster_builder_minimalist_contract(tmp_path: Path) -> None:
    import sys

    tools_dir = Path(__file__).resolve().parents[1] / ".data" / "grammar" / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import build_clusters as bc

    sample_raw = tmp_path / "n2.json"
    sample_raw.write_text(
        json.dumps(
            {
                "level": "N2",
                "pages": [
                    {
                        "pdf_page": 120,
                        "printed_page": 93,
                        "lines": [
                            {"bbox": [30, 100, 200, 112], "text": "1.～わけにはいかない"},
                            {"bbox": [30, 120, 260, 132], "text": "接続　动词辞书形＋わけにはいかない"},
                            {"bbox": [30, 140, 380, 152], "text": "説明　表示受情理或责任约束，“不能……”"},
                            {"bbox": [30, 160, 420, 172], "text": "例文　△明日は試験だから、寝るわけにはいかない。/明天考试，不能睡。"},
                            {"bbox": [30, 180, 420, 192], "text": "注意　双重否定「～ないわけにはいかない」表示“不得不……”"},
                            {"bbox": [30, 210, 200, 222], "text": "2.～わけではない"},
                            {"bbox": [30, 230, 260, 242], "text": "接続　普通形＋わけではない"},
                            {"bbox": [30, 250, 380, 262], "text": "説明　表示部分否定，“并非……”"},
                            {"bbox": [30, 270, 420, 282], "text": "例文　△嫌いなわけではない。/并不是讨厌。"},
                        ],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    entries = bc.parse_level_entries(sample_raw)
    assert len(entries) == 2
    rec = bc._build_cluster_record("N2", 1, "wake", "辨析", entries)
    assert rec["summary"] == ""
    assert "わけにはいかない" in rec["patterns"]
    assert "| 句型 | 接续 | 含义 | 例句 |" in rec["markdown_body"]


