from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Optional

from app.schemas import SaveKnowledgeNoteRequest, UpsertBookmarkRequest
from app.study.github_sync import (
    GitHubConflictError,
    GitHubNotFound,
    GitHubSyncError,
    GitHubSyncService,
    snapshot_fingerprint,
)
from app.study.logger import StudyLogger


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


class _FakeRepo:
    def __init__(self, private: bool = True) -> None:
        self.private = private
        self.files: dict[str, str] = {}
        self.puts = 0
        self.put_error: Optional[Exception] = None


class _FakeHub:
    def __init__(self) -> None:
        self.repos: dict[str, _FakeRepo] = {}

    def add_repo(self, name: str, private: bool = True) -> _FakeRepo:
        repo = _FakeRepo(private=private)
        self.repos[name] = repo
        return repo

    def client(self, token: str, repo: str) -> "_FakeClient":
        return _FakeClient(self, token, repo)


class _FakeClient:
    def __init__(self, hub: _FakeHub, token: str, repo: str) -> None:
        self.hub = hub
        self.token = token
        self.repo = repo

    def _repo(self) -> _FakeRepo:
        r = self.hub.repos.get(self.repo)
        if r is None:
            raise GitHubNotFound(f"仓库 {self.repo} 不存在")
        return r

    def get_authenticated_user(self) -> str:
        if self.token != "good-token":
            raise GitHubSyncError("GitHub 令牌无效或已过期，请重新生成并填写")
        return "tester"

    def get_repo(self) -> dict[str, Any]:
        r = self._repo()
        return {
            "private": r.private,
            "default_branch": "main",
            "full_name": self.repo,
            "permissions": {"push": True, "pull": True},
        }

    def list_dir(self, path: str, ref: str) -> list[dict[str, Any]]:
        r = self._repo()
        prefix = path.rstrip("/") + "/"
        out: list[dict[str, Any]] = []
        for p, text in sorted(r.files.items()):
            rest = p[len(prefix):] if p.startswith(prefix) else ""
            if rest and "/" not in rest:
                out.append({"type": "file", "name": rest, "path": p, "sha": _sha(text)})
        return out

    def get_file_text(self, path: str, ref: str) -> Optional[tuple[str, str]]:
        r = self._repo()
        text = r.files.get(path)
        if text is None:
            return None
        return text, _sha(text)

    def put_file(
        self, path: str, text: str, message: str, *, sha: Optional[str], branch: str
    ) -> None:
        r = self._repo()
        if r.put_error is not None:
            raise r.put_error
        existing = r.files.get(path)
        existing_sha = _sha(existing) if existing is not None else None
        if (existing is None and sha is not None) or (
            existing is not None and sha != existing_sha
        ):
            raise GitHubConflictError("sha mismatch")
        r.files[path] = text
        r.puts += 1

    def close(self) -> None:
        pass


def _make_service(
    hub: _FakeHub,
    logger: StudyLogger,
    state_path: Path,
    device_name: str,
    *,
    repo: str = "me/koma-study-data",
    token: str = "good-token",
) -> GitHubSyncService:
    cfg = {"enabled": True, "repo": repo, "token": token, "device_name": device_name}
    return GitHubSyncService(
        logger=logger,
        state_path=state_path,
        interval_sec=3600,
        debounce_sec=0.01,
        client_factory=hub.client,
        config_getter=lambda: dict(cfg),
    )


def test_bookmark_delete_creates_tombstone(tmp_path: Path) -> None:
    logger = StudyLogger(db_path=tmp_path / "a.sqlite")
    saved = logger.upsert_bookmark(
        UpsertBookmarkRequest(
            language="ja", surface="進路", meaning="出路", usage_note="名词"
        )
    )
    assert saved.updated_at

    export = logger.export_sync_data()
    assert [b["key"] for b in export["bookmarks"]] == ["ja:進路"]
    assert export["bookmark_tombstones"] == {}

    assert logger.toggle_bookmark(language="ja", surface="進路", bookmarked=False) is False
    export = logger.export_sync_data()
    assert export["bookmarks"] == []
    assert "ja:進路" in export["bookmark_tombstones"]

    # Re-adding clears the tombstone and bumps updated_at.
    again = logger.upsert_bookmark(
        UpsertBookmarkRequest(
            language="ja", surface="進路", meaning="出路（重收）"
        )
    )
    export = logger.export_sync_data()
    assert export["bookmark_tombstones"] == {}
    assert export["bookmarks"][0]["updated_at"] == again.updated_at


def test_merge_remote_bookmarks_notes_and_grammar(tmp_path: Path) -> None:
    logger = StudyLogger(db_path=tmp_path / "local.sqlite")
    base = "2026-12-01T00:00:00+00:00"
    newer = "2026-12-02T00:00:00+00:00"
    oldest = "2026-11-01T00:00:00+00:00"

    snapshot = {
        "schema": 1,
        "device_id": "other",
        "bookmarks": [
            {
                "key": "ja:進路",
                "language": "ja",
                "surface": "進路",
                "reading": "しんろ",
                "meaning": "出路",
                "cue_text": "進路も受験も一人で決めちゃって。",
                "usage_note": "来自另一台电脑",
                "created_at": base,
                "srs_reps": 2,
                "srs_interval_days": 3.0,
                "srs_ease": 2.6,
                "updated_at": base,
            }
        ],
        "bookmark_tombstones": {},
        "knowledge_notes": [
            {
                "note_id": "n1",
                "language": "ja",
                "title": "〜ちゃう",
                "summary": "表示完成或遗憾",
                "examples": [{"text": "決めちゃって", "translation": "擅自决定了", "source_title": "EP01"}],
                "updated_at": base,
            }
        ],
        "knowledge_note_tombstones": {},
        "grammar_progress": [
            {
                "cluster_id": "c1",
                "mastery": "模糊",
                "weak_sub_items": ["w1"],
                "note": "注意音便",
                "updated_at": base,
            }
        ],
    }
    stats = logger.merge_sync_data(snapshot)
    assert stats["bookmarks_added"] == 1
    assert stats["notes_added"] == 1
    assert stats["grammar_updated"] == 1
    assert logger.list_bookmarks()[0].usage_note == "来自另一台电脑"

    # Older remote record must not overwrite a newer local one.
    local = logger.list_bookmarks()[0]
    older_snapshot = json.loads(json.dumps(snapshot))
    older_snapshot["bookmarks"][0]["usage_note"] = "旧内容"
    older_snapshot["bookmarks"][0]["updated_at"] = oldest
    stats_old = logger.merge_sync_data(older_snapshot)
    assert stats_old["bookmarks_updated"] == 0
    assert logger.list_bookmarks()[0].usage_note == "来自另一台电脑"
    assert logger.list_bookmarks()[0].updated_at == local.updated_at

    # Newer remote record overwrites local.
    newer_snapshot = json.loads(json.dumps(snapshot))
    newer_snapshot["bookmarks"][0]["usage_note"] = "更新后的附注"
    newer_snapshot["bookmarks"][0]["updated_at"] = newer
    newer_snapshot["knowledge_notes"][0]["summary"] = "更新后的解析"
    newer_snapshot["knowledge_notes"][0]["updated_at"] = newer
    newer_snapshot["grammar_progress"][0]["mastery"] = "掌握"
    newer_snapshot["grammar_progress"][0]["updated_at"] = newer
    stats_new = logger.merge_sync_data(newer_snapshot)
    assert stats_new["bookmarks_updated"] == 1
    assert stats_new["notes_updated"] == 1
    assert stats_new["grammar_updated"] == 1
    assert logger.list_bookmarks()[0].usage_note == "更新后的附注"
    assert logger.list_knowledge_notes()[0].summary == "更新后的解析"
    assert logger.get_grammar_progress_map()["c1"]["mastery"] == "掌握"

    # Remote tombstone newer than local edit deletes the record.
    delete_snap = {
        "bookmarks": [],
        "bookmark_tombstones": {"ja:進路": "2026-12-03T00:00:00+00:00"},
        "knowledge_notes": [],
        "knowledge_note_tombstones": {"n1": "2026-12-03T00:00:00+00:00"},
        "grammar_progress": [],
    }
    stats_del = logger.merge_sync_data(delete_snap)
    assert stats_del["bookmarks_deleted"] == 1
    assert stats_del["notes_deleted"] == 1
    assert logger.list_bookmarks() == []
    assert logger.list_knowledge_notes() == []

    # A remote record newer than the tombstone resurrects the item.
    resurrect = json.loads(json.dumps(snapshot))
    resurrect["bookmarks"][0]["updated_at"] = "2026-12-04T00:00:00+00:00"
    resurrect["bookmarks"][0]["usage_note"] = "重新收藏"
    stats_re = logger.merge_sync_data(resurrect)
    assert stats_re["bookmarks_added"] == 1
    assert logger.list_bookmarks()[0].usage_note == "重新收藏"
    assert "ja:進路" not in logger.export_sync_data()["bookmark_tombstones"]


def test_two_device_full_sync_flow(tmp_path: Path) -> None:
    hub = _FakeHub()
    repo = hub.add_repo("me/koma-study-data", private=True)

    logger_a = StudyLogger(db_path=tmp_path / "a.sqlite")
    logger_b = StudyLogger(db_path=tmp_path / "b.sqlite")
    svc_a = _make_service(hub, logger_a, tmp_path / "a.state.json", "PC-A")
    svc_b = _make_service(hub, logger_b, tmp_path / "b.state.json", "Laptop-B")

    logger_a.upsert_bookmark(
        UpsertBookmarkRequest(
            language="ja", surface="申し分ない", meaning="无可挑剔", usage_note="原型卡"
        )
    )
    logger_a.save_knowledge_note(
        SaveKnowledgeNoteRequest(
            language="ja",
            title="〜ちゃう",
            summary="完成/遗憾",
            cue_text="決めちゃって",
            cue_translation="擅自决定了",
            source_title="EP01",
        )
    )
    logger_a.upsert_grammar_progress("c1", mastery="模糊", note="重点")

    res_a1 = svc_a.sync_now()
    assert res_a1["ok"] is True and res_a1["pushed"] is True
    assert len(repo.files) == 1
    devices = json.loads(next(iter(repo.files.values())))
    assert devices["device_id"] == svc_a.status()["device_id"]

    # Second sync with no changes must not push again.
    puts_before = repo.puts
    res_a2 = svc_a.sync_now()
    assert res_a2["ok"] is True and res_a2["pushed"] is False
    assert repo.puts == puts_before

    # Device B pulls everything.
    res_b1 = svc_b.sync_now()
    assert res_b1["ok"] is True
    assert res_b1["bookmarks_added"] == 1
    assert res_b1["notes_added"] == 1
    assert res_b1["grammar_updated"] == 1
    assert logger_b.list_bookmarks()[0].usage_note == "原型卡"
    assert logger_b.list_knowledge_notes()[0].title == "〜ちゃう"
    assert logger_b.get_grammar_progress_map()["c1"]["mastery"] == "模糊"
    assert len(repo.files) == 2

    # B deletes the bookmark and the note; A should receive the deletions.
    logger_b.toggle_bookmark(language="ja", surface="申し分ない", bookmarked=False)
    note_id = logger_b.list_knowledge_notes()[0].note_id
    logger_b.delete_knowledge_note(note_id)
    res_b2 = svc_b.sync_now()
    assert res_b2["ok"] is True and res_b2["pushed"] is True

    res_a3 = svc_a.sync_now()
    assert res_a3["ok"] is True
    assert res_a3["bookmarks_deleted"] == 1
    assert res_a3["notes_deleted"] == 1
    assert logger_a.list_bookmarks() == []
    assert logger_a.list_knowledge_notes() == []

    # A re-adds the same word later; B gets it back (tombstone overwritten by newer record).
    logger_a.upsert_bookmark(
        UpsertBookmarkRequest(language="ja", surface="申し分ない", meaning="再收藏")
    )
    assert svc_a.sync_now()["ok"] is True
    res_b3 = svc_b.sync_now()
    assert res_b3["ok"] is True
    assert res_b3["bookmarks_added"] == 1
    assert logger_b.list_bookmarks()[0].meaning == "再收藏"

    # Fingerprint ignores generated_at / device_name.
    snap = json.loads(next(iter(repo.files.values())))
    other = dict(snap)
    other["generated_at"] = "2099-01-01T00:00:00+00:00"
    other["device_name"] = "renamed"
    assert snapshot_fingerprint(snap) == snapshot_fingerprint(other)


def test_public_repo_is_rejected(tmp_path: Path) -> None:
    hub = _FakeHub()
    repo = hub.add_repo("me/public-data", private=False)
    logger = StudyLogger(db_path=tmp_path / "a.sqlite")
    svc = _make_service(hub, logger, tmp_path / "a.state.json", "PC-A", repo="me/public-data")

    res = svc.sync_now()
    assert res["ok"] is False
    assert "私有仓库" in res["message"]
    assert repo.files == {}
    assert "私有仓库" in svc.status()["last_error"]

    test = svc.test_connection()
    assert test["ok"] is False
    assert "私有" in test["message"]


def test_connection_test_and_missing_config(tmp_path: Path) -> None:
    hub = _FakeHub()
    hub.add_repo("me/koma-study-data", private=True)
    logger = StudyLogger(db_path=tmp_path / "a.sqlite")

    ok_svc = _make_service(hub, logger, tmp_path / "ok.state.json", "PC-A")
    ok = ok_svc.test_connection()
    assert ok["ok"] is True
    assert ok["login"] == "tester"

    bad_token = _make_service(
        hub, logger, tmp_path / "bad.state.json", "PC-A", token="expired-token"
    )
    bad = bad_token.test_connection()
    assert bad["ok"] is False
    assert "令牌无效" in bad["message"]

    empty = _make_service(hub, logger, tmp_path / "empty.state.json", "PC-A", repo="", token="")
    assert empty.sync_now()["ok"] is False
    assert empty.status()["configured"] is False
    assert empty.status()["device_id"].startswith("koma-")

def test_sentence_bookmark_manual_note_roundtrip(tmp_path: Path) -> None:
    logger = StudyLogger(db_path=tmp_path / "notes.sqlite")
    sentence = "進路も受験も一人で決めちゃって。"
    assert (
        logger.toggle_bookmark(
            language="ja",
            surface=sentence,
            meaning="出路和考试都一个人决定了。",
            cue_text=sentence,
            bookmarked=True,
        )
        is True
    )
    before = logger.list_bookmarks()[0]
    assert before.usage_note == ""

    # 手动给句子收藏添加笔记（replace 语义，且不能冲掉原有译文/原句）。
    saved = logger.upsert_bookmark(
        UpsertBookmarkRequest(
            language="ja",
            surface=sentence,
            usage_note="句尾ちゃう带一点无奈",
            replace_usage_note=True,
        )
    )
    assert saved.usage_note == "句尾ちゃう带一点无奈"
    assert saved.meaning == "出路和考试都一个人决定了。"
    assert saved.cue_text == sentence
    export = logger.export_sync_data()
    assert export["bookmarks"][0]["usage_note"] == "句尾ちゃう带一点无奈"

    # 编辑：整段替换而不是追加。
    edited = logger.upsert_bookmark(
        UpsertBookmarkRequest(
            language="ja",
            surface=sentence,
            usage_note="口语里常用来表达无奈",
            replace_usage_note=True,
        )
    )
    assert edited.usage_note == "口语里常用来表达无奈"

    # 清空笔记后译文与原句仍在。
    cleared = logger.upsert_bookmark(
        UpsertBookmarkRequest(
            language="ja",
            surface=sentence,
            usage_note="   ",
            replace_usage_note=True,
        )
    )
    assert cleared.usage_note == ""
    assert cleared.meaning == "出路和考试都一个人决定了。"
