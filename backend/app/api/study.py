from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Optional

import httpx
from fastapi import APIRouter, HTTPException, Query

from app.config import settings
from app.schemas import (
    ActiveStudyContextResponse,
    BookmarkItem,
    CueDiscussionsResponse,
    KnowledgeNoteItem,
    Language,
    ReviewBookmarkRequest,
    SaveCueDiscussionRequest,
    SaveKnowledgeNoteRequest,
    StudyEventRequest,
    StudySummaryResponse,
    UpsertBookmarkRequest,
    UpsertBookmarkResponse,
)
from app.study.logger import study_logger, write_feishu_inbox_markdown
from app.study.rule_feedback import rule_feedback_store

router = APIRouter(prefix="/api/study", tags=["study"])


def _notify_sync() -> None:
    """Schedule a debounced background GitHub snapshot sync after study data changes."""
    try:
        from app.study.github_sync import github_sync

        github_sync.notify_change()
    except Exception:
        pass


@router.get("/bookmarks", response_model=list[BookmarkItem])
async def get_bookmarks(
    language: Optional[Language] = Query(default=None),
) -> list[BookmarkItem]:
    return study_logger.list_bookmarks(language=language)


@router.put("/bookmarks", response_model=UpsertBookmarkResponse)
async def upsert_bookmark(req: UpsertBookmarkRequest) -> UpsertBookmarkResponse:
    try:
        item = study_logger.upsert_bookmark(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _notify_sync()
    return UpsertBookmarkResponse(
        ok=True,
        item=item,
        bookmarks=study_logger.list_bookmarks(),
    )


@router.delete("/bookmarks")
async def remove_bookmark(key: str = Query(...)) -> dict[str, Any]:
    if ":" in key:
        lang_part, surf_part = key.split(":", 1)
        lang: Language = "en" if lang_part == "en" else "ja"
        study_logger.toggle_bookmark(language=lang, surface=surf_part, bookmarked=False)
    bookmarks = study_logger.list_bookmarks()
    _notify_sync()
    return {"ok": True, "bookmarks": [b.model_dump() for b in bookmarks]}


@router.post("/bookmarks/review", response_model=BookmarkItem)
async def review_bookmark_card(req: ReviewBookmarkRequest) -> BookmarkItem:
    updated = study_logger.review_bookmark(key=req.key, rating=req.rating)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"未找到收藏项: {req.key}")
    _notify_sync()
    return updated


@router.post("/events")
async def record_study_event(req: StudyEventRequest) -> dict[str, Any]:
    event_id = study_logger.log_event(req)
    bookmarked_state: Optional[bool] = None

    if req.event_type == "bookmark_toggle" and req.surface:
        bookmarked_state = study_logger.toggle_bookmark(
            language=req.language,
            surface=req.surface,
            reading=req.reading or "",
            meaning=req.meaning or "",
            cue_text=req.cue_text or "",
            bookmarked=req.bookmarked,
            context_surface=req.context_surface or "",
            usage_note=req.usage_note or "",
        )

    if bookmarked_state is not None:
        _notify_sync()
    bookmarks = study_logger.list_bookmarks()
    resp: dict[str, Any] = {
        "ok": True,
        "event_id": event_id,
        "bookmarks": [b.model_dump() for b in bookmarks],
    }
    if bookmarked_state is not None:
        resp["bookmarked"] = bookmarked_state
    return resp


@router.get("/notes", response_model=list[KnowledgeNoteItem])
async def get_knowledge_notes(
    language: Optional[Language] = Query(default=None),
) -> list[KnowledgeNoteItem]:
    return study_logger.list_knowledge_notes(language=language)


@router.post("/notes", response_model=KnowledgeNoteItem)
async def save_knowledge_note(req: SaveKnowledgeNoteRequest) -> KnowledgeNoteItem:
    note = study_logger.save_knowledge_note(req)
    _notify_sync()
    return note


@router.delete("/notes/{note_id}")
async def remove_knowledge_note(note_id: str) -> dict[str, Any]:
    study_logger.delete_knowledge_note(note_id)
    _notify_sync()
    return {"ok": True}


@router.get("/discussions", response_model=CueDiscussionsResponse)
async def get_cue_discussions(
    session_id: str = Query(...),
) -> CueDiscussionsResponse:
    threads = study_logger.list_cue_discussions(session_id)
    return CueDiscussionsResponse(session_id=session_id, threads=threads)


@router.put("/discussions")
async def save_cue_discussion(req: SaveCueDiscussionRequest) -> dict[str, Any]:
    lh, count = study_logger.save_cue_discussion(req)
    return {"ok": True, "line_hash": lh, "count": count}


@router.delete("/discussions")
async def delete_cue_discussion(
    session_id: str = Query(...),
    line_hash: str = Query(default=""),
    cue_text: str = Query(default=""),
    language: Language = Query(default="ja"),
) -> dict[str, Any]:
    study_logger.delete_cue_discussion(
        session_id=session_id,
        line_hash=line_hash,
        cue_text=cue_text,
        language=language,
    )
    return {"ok": True}


@router.get("/summary", response_model=StudySummaryResponse)
async def get_study_summary(
    date: Optional[str] = Query(default=None),
) -> StudySummaryResponse:
    raw = study_logger.build_daily_summary(date_prefix=date)
    return StudySummaryResponse(
        **raw,
        rule_feedback_count=rule_feedback_store.count(),
        imcp_configured=bool(settings.imcp_url.strip()) or (settings.resolved_feishu_inbox_dir() is not None),
        feishu_inbox_configured=settings.resolved_feishu_inbox_dir() is not None,
    )


@router.get("/active-context", response_model=ActiveStudyContextResponse)
async def get_active_study_context() -> ActiveStudyContextResponse:
    ctx_file = settings.data_dir / "active_study_context.json"
    raw_ctx: dict[str, Any] = {}
    if ctx_file.exists():
        try:
            raw_ctx = json.loads(ctx_file.read_text(encoding="utf-8"))
        except Exception:
            raw_ctx = {}

    now_iso = datetime.now(timezone.utc).isoformat()
    all_bms = study_logger.list_bookmarks()
    due_bms = [
        b
        for b in all_bms
        if not b.next_review_at or b.next_review_at <= now_iso
    ][:20]

    active_sess = raw_ctx.get("active_session") if isinstance(raw_ctx.get("active_session"), dict) else None
    active_gram = raw_ctx.get("active_grammar_focus") if isinstance(raw_ctx.get("active_grammar_focus"), dict) else None

    guide_lines: list[str] = ["【回声当前共读上下文（供 Sesame / ChatGPT 语音伴读感知）】"]
    if active_sess:
        lang_name = "英语" if active_sess.get("language") == "en" else "日语"
        guide_lines.append(
            f"当前精读内容：《{active_sess.get('title', '')}》（{lang_name} · {active_sess.get('source_kind', '')}）"
        )
        excerpt = str(active_sess.get("text_excerpt") or "").strip()
        if excerpt:
            guide_lines.append(f"正文节选：\n{excerpt[:1800]}")
    if active_gram:
        guide_lines.append(f"\n今日点播语法专题：《{active_gram.get('title', '')}》（{active_gram.get('level', '')}）")
        weak_pts = active_gram.get("weak_points") or []
        if weak_pts:
            guide_lines.append("用户圈选的易错特例（请只围绕这几项横向对比提问，跳过常规项）：")
            for wp in weak_pts:
                guide_lines.append(f"- {wp}")
    if due_bms:
        vocab_preview = "、".join(
            f"{b.surface}({b.meaning})" if b.meaning else b.surface for b in due_bms[:10]
        )
        guide_lines.append(f"\n近期积累待巩固生词：{vocab_preview}")

    return ActiveStudyContextResponse(
        updated_at=str(raw_ctx.get("updated_at") or now_iso),
        active_session=active_sess,
        active_grammar_focus=active_gram,
        due_bookmarks=due_bms,
        sesame_guide_prompt="\n".join(guide_lines),
    )


@router.get("/rule-feedback")
async def get_rule_feedback(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    entries = rule_feedback_store.list_entries(limit=limit)
    return {
        "count": rule_feedback_store.count(),
        "file_path": str(rule_feedback_store.file_path),
        "entries": entries,
    }


@router.post("/sync-imcp")
async def sync_to_imcp(date: Optional[str] = Query(default=None)) -> dict[str, Any]:
    summary = study_logger.build_daily_summary(date_prefix=date)
    url = settings.imcp_url.strip()
    inbox_dir = settings.resolved_feishu_inbox_dir()
    if not url and inbox_dir is None:
        raise HTTPException(
            status_code=400,
            detail="尚未配置 i-mcp 地址或本地 feishu-study 目录（可在右上角「设置」中配置）",
        )

    bookmarks = study_logger.list_bookmarks()
    sentence_bms = [
        {"text": b.surface, "translation": b.meaning, "language": b.language}
        for b in bookmarks
        if b.cue_text and b.surface == b.cue_text
    ]
    vocab_bms = [
        {
            "surface": b.surface,
            "reading": b.reading,
            "meaning": b.meaning,
            "cue_text": b.cue_text,
            "language": b.language,
            **({"usage_note": b.usage_note} if b.usage_note else {}),
        }
        for b in bookmarks
        if not (b.cue_text and b.surface == b.cue_text)
    ]

    inbox_written_files: list[str] = []
    if inbox_dir is not None:
        for lang_code, subj_name in (("ja", "日语"), ("en", "英语")):
            lang_vocabs = [v for v in vocab_bms if v["language"] == lang_code][:15]
            lang_notes = [n for n in summary["knowledge_notes"] if n.language == lang_code][:8]
            if not lang_vocabs and not lang_notes:
                continue
            lines: list[str] = []
            for v in lang_vocabs:
                note_part = f"原句：{v['cue_text']}" if v.get("cue_text") else v.get("meaning", "")
                lines.append(f"- 知识点：{v['surface']} | 结果：不会 | 备注：{v.get('meaning', '')}（{note_part[:60]}）")
            for n in lang_notes:
                lines.append(f"- 知识点：{n.title} | 结果：错 | 备注：{n.summary[:80]}")
            lines.append("口语：没做 | 备注：回声日常输入生词与笔记自动归集")
            lines.append("纠正：\n- 无")
            lines.append("新发现的问题：来自回声精读工作台的新增收藏词句")
            written_fp = write_feishu_inbox_markdown(
                subject=subj_name,
                body_lines=lines,
                date_str=summary["date"],
            )
            if written_fp:
                inbox_written_files.append(written_fp)

    # Pure high-signal knowledge assets ONLY — zero mechanical click/episode counts
    payload = {
        "source": "echo-workbench",
        "date": summary["date"],
        "bookmarked_vocab": vocab_bms,
        "knowledge_notes": [n.model_dump() for n in summary["knowledge_notes"]],
        "bookmarked_sentences": sentence_bms,
        "markdown_digest": summary["markdown_digest"],
    }

    if url:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                res = await client.post(url, json=payload)
                res.raise_for_status()
            return {
                "ok": True,
                "synced_to": url,
                "inbox_files": inbox_written_files,
                "summary": summary,
            }
        except Exception as exc:
            if inbox_written_files:
                return {
                    "ok": True,
                    "synced_to": "local_feishu_inbox",
                    "inbox_files": inbox_written_files,
                    "warning": f"远程 i-mcp 未响应，已写入本地收件箱: {exc}",
                    "summary": summary,
                }
            raise HTTPException(status_code=502, detail=f"同步至 i-mcp 失败: {exc}") from exc

    return {
        "ok": True,
        "synced_to": "local_feishu_inbox",
        "inbox_files": inbox_written_files,
        "summary": summary,
    }
