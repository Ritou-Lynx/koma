from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import os
import uuid
from pathlib import Path
from typing import Any, AsyncIterator, Optional

from fastapi import APIRouter, Body, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.ai.calibrator import (
    align_and_validate_phrases,
    calibrate_cache,
    propose_surgical_cue_patch,
    recompute_single_cue,
    translate_missing_cues,
)
from app.ai.router import ai_router
from app.cache.manager import compute_line_hash as cache_line_hash
from app.config import settings
from app.nlp.tokenizer import has_kanji, katakana_to_hiragana, tokenize_text
from app.schemas import (
    AskAIRequest,
    Cue,
    DirectUpdateCueRequest,
    EchoCacheV1,
    EnrichSessionResponse,
    Language,
    ProposeCuePatchRequest,
    ProposeCuePatchResponse,
    RecomputeCueRequest,
    RecomputeCueResponse,
    RubyToken,
    StudyEventRequest,
    TranslateSessionResponse,
)
from app.session_store import SessionRecord, session_store
from app.study.logger import study_logger
from app.study.rule_feedback import rule_feedback_store
from app.web.search import (
    WebSearchOutcome,
    format_search_block,
    search_web,
    should_search,
)

router = APIRouter(prefix="/api", tags=["ai"])

_ASK_SYSTEM_PROMPT = (
    "你是 Echo 视频外语精读工作台的语言学共读导师。\n"
    "请以语法准确性为前提解答台词问题：清晰区分独立实词与语法功能结构（助动词复合活用、口语缩约、固定句型与语气助词），"
    "粒度适中——既不要笼统地把半句话糊成一团，也不要把完整的语法组合机械切碎成单字词素。回答简洁直接，不讲空话。"
)


class StatelessRecomputeCueRequest(BaseModel):
    session_id: Optional[str] = None
    language: Language = "ja"
    cue_index: int = 0
    text: Optional[str] = None
    translation: Optional[str] = None
    instruction: Optional[str] = None
    discussion: list[dict[str, str]] = Field(default_factory=list)
    record_feedback: bool = False
    cue: Optional[Cue] = None
    cues: list[Cue] = Field(default_factory=list)
    cues_window: list[Cue] = Field(default_factory=list)


def _persist_session_cache(record: SessionRecord, data: EchoCacheV1) -> Optional[str]:
    """
    Persist updated EchoCacheV1 to companion .echo.cache.json via Worker-1's cache_manager
    when available, with safe direct JSON write fallback.
    """
    saved_path: Optional[str] = record.cache_path

    try:
        from app.cache.manager import cache_manager  # type: ignore[import-not-found]

        for method_name in ("save_cache", "save", "write_cache", "persist"):
            fn = getattr(cache_manager, method_name, None)
            if callable(fn):
                sig = inspect.signature(fn)
                kwargs: dict[str, Any] = {}
                for param_name in sig.parameters:
                    if param_name in ("data", "cache", "cache_data"):
                        kwargs[param_name] = data
                    elif param_name == "video_path":
                        kwargs[param_name] = record.video_path
                    elif param_name == "subtitle_path":
                        kwargs[param_name] = record.subtitle_path
                    elif param_name in ("target_path", "cache_path") and record.cache_path:
                        kwargs[param_name] = Path(record.cache_path)
                    elif param_name == "session_id":
                        kwargs[param_name] = record.session_id
                res = fn(**kwargs) if kwargs else fn(data)
                if isinstance(res, (str, Path)):
                    saved_path = str(res)
                break
    except Exception:
        pass

    # Fallback / guarantee companion file write when path is known or derivable
    target_fp: Optional[Path] = None
    if saved_path:
        target_fp = Path(saved_path)
    elif record.video_path:
        vp = Path(record.video_path)
        if vp.parent.exists():
            target_fp = vp.with_suffix(".echo.cache.json")

    if target_fp is not None:
        try:
            target_fp.parent.mkdir(parents=True, exist_ok=True)
            target_fp.write_text(
                json.dumps(data.model_dump(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            saved_path = str(target_fp)
        except Exception:
            pass
    elif record.source_kind != "sample":
        fallback_dir = settings.data_dir / "caches"
        fallback_dir.mkdir(parents=True, exist_ok=True)
        fp = fallback_dir / f"{record.session_id}.echo.cache.json"
        fp.write_text(
            json.dumps(data.model_dump(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        saved_path = str(fp)

    return saved_path


def _resolve_cue_position(cues: list[Cue], cue_index: int) -> int:
    if not cues:
        return -1
    if 0 <= cue_index < len(cues) and cues[cue_index].index == cue_index:
        return cue_index
    for idx, c in enumerate(cues):
        if c.index == cue_index:
            return idx
    if 0 <= cue_index < len(cues):
        return cue_index
    return max(0, min(cue_index, len(cues) - 1))


def build_ask_context_prompt(
    req: AskAIRequest, search_block: str = ""
) -> tuple[str, Optional[Cue], list[Cue]]:
    """
    Assemble Ask AI prompt with:
    - [cue_index - 3 : cue_index + 4] surrounding dialogue window from session_store (if session_id matches)
      or req.cues_window otherwise;
    - selection_surface & selection_meaning;
    - prior chat history;
    - user's question;
    - optional cited web-search material (search_block).
    Returns (assembled_prompt, current_cue, resolved_window).
    """
    source_cues: list[Cue] = []
    language = req.language

    if req.session_id:
        rec = session_store.get(req.session_id)
        if rec and rec.data.cues:
            source_cues = rec.data.cues
            language = rec.data.language

    if source_cues:
        pos = _resolve_cue_position(source_cues, req.cue_index)
        win_start = max(0, pos - 3)
        win_end = min(len(source_cues), pos + 4)
        window = source_cues[win_start:win_end]
        current_cue: Optional[Cue] = source_cues[pos] if pos >= 0 else None
    elif req.cues_window:
        pos = _resolve_cue_position(req.cues_window, req.cue_index)
        if len(req.cues_window) > 7 and pos >= 0:
            win_start = max(0, pos - 3)
            win_end = min(len(req.cues_window), pos + 4)
            window = req.cues_window[win_start:win_end]
        else:
            window = list(req.cues_window)
        current_cue = req.cues_window[pos] if pos >= 0 else None
    else:
        window = []
        current_cue = None

    lines: list[str] = [
        f"学习语种：{'日语 (Japanese)' if language == 'ja' else '英语 (English)'}"
    ]

    if current_cue is not None:
        lines.append(f"【当前台词】{current_cue.text}")
        if current_cue.translation:
            lines.append(f"【参考译文】{current_cue.translation}")

    if window:
        lines.append("\n【前后对白语境（当前句 + 前后各 3 句）】")
        for c in window:
            is_curr = current_cue is not None and c.index == current_cue.index and c.text == current_cue.text
            prefix = ">>> " if is_curr else "    "
            speaker_tag = f"{c.speaker}: " if c.speaker else ""
            trans_tag = f" | 译: {c.translation}" if c.translation else ""
            lines.append(f"{prefix}[{c.index}] {speaker_tag}{c.text}{trans_tag}")

    if req.selection_surface:
        lines.append(f"\n【当前选中词组】{req.selection_surface}")
        if req.selection_meaning:
            lines.append(f"【选中词组已知释义】{req.selection_meaning}")

    if req.history:
        lines.append("\n【前序对话历史】")
        for turn in req.history[-8:]:
            role_label = "用户" if turn.role == "user" else "AI"
            lines.append(f"{role_label}：{turn.text}")

    lines.append(f"\n【用户追问】{req.question}")
    if search_block.strip():
        lines.append(search_block.strip())
    return "\n".join(lines), current_cue, window


@router.post("/sessions/{session_id}/enrich", response_model=EnrichSessionResponse)
async def enrich_session(
    session_id: str,
    force: bool = Query(default=False),
) -> EnrichSessionResponse:
    rec = session_store.get(session_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")

    should_force = force or (
        not rec.enriched and "prebake" not in (rec.data.generated_by or "")
    )
    updated_data, updated_cues, provider = await calibrate_cache(
        rec.data,
        force=should_force,
    )
    saved_cache_path = _persist_session_cache(rec, updated_data)
    is_enriched = provider != "heuristic" or rec.enriched
    session_store.update_data(
        session_id,
        updated_data,
        enriched=is_enriched,
        cache_path=saved_cache_path,
    )

    return EnrichSessionResponse(
        session_id=session_id,
        updated_cues=updated_cues,
        total_cues=len(updated_data.cues),
        provider=provider,
        cache_path=saved_cache_path,
        data=updated_data,
    )


@router.post("/sessions/{session_id}/translate", response_model=TranslateSessionResponse)
async def translate_session_cues(
    session_id: str,
    force: bool = Query(default=False),
) -> TranslateSessionResponse:
    rec = session_store.get(session_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")

    updated_data, translated_count, provider = await translate_missing_cues(
        rec.data,
        force=force,
        on_batch_done=lambda partial: _persist_session_cache(rec, partial),
    )
    saved_cache_path = _persist_session_cache(rec, updated_data)
    session_store.update_data(
        session_id,
        updated_data,
        cache_path=saved_cache_path,
    )

    return TranslateSessionResponse(
        session_id=session_id,
        translated_cues=translated_count,
        total_cues=len(updated_data.cues),
        provider=provider,
        cache_path=saved_cache_path,
        data=updated_data,
    )


@router.post(
    "/sessions/{session_id}/cues/{cue_index}/recompute",
    response_model=RecomputeCueResponse,
)
async def recompute_session_cue(
    session_id: str,
    cue_index: int,
    req: Optional[RecomputeCueRequest] = Body(default=None),
) -> RecomputeCueResponse:
    rec = session_store.get(session_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")

    pos = _resolve_cue_position(rec.data.cues, cue_index)
    if pos < 0 or pos >= len(rec.data.cues):
        raise HTTPException(status_code=404, detail=f"Cue {cue_index} not found")

    target = rec.data.cues[pos]
    before_snapshot = target.model_copy(deep=True)
    instruction = ""
    discussion_dicts: list[dict[str, str]] = []
    should_log_feedback = False

    if req is not None:
        if req.text is not None:
            target.text = req.text
        if req.translation is not None:
            target.translation = req.translation
        instruction = (req.instruction or "").strip()
        discussion_dicts = [m.model_dump() for m in (req.discussion or [])]
        should_log_feedback = bool(req.record_feedback or instruction or discussion_dicts)

    # Fast path: direct manual furigana/token edit without waiting on an LLM call
    if req is not None and req.tokens is not None:
        joined = "".join(t.surface for t in req.tokens)
        if joined == target.text:
            target.tokens = [
                RubyToken(
                    surface=t.surface,
                    reading=(
                        katakana_to_hiragana(t.reading.strip())
                        if rec.data.language == "ja" and has_kanji(t.surface)
                        else ""
                    ),
                )
                for t in req.tokens
                if t.surface
            ]
            target.line_hash = cache_line_hash(rec.data.language, target.text)
            saved_cache_path = _persist_session_cache(rec, rec.data)
            session_store.update_data(
                session_id,
                rec.data,
                cache_path=saved_cache_path,
            )
            feedback_logged = False
            try:
                rule_feedback_store.record(
                    language=rec.data.language,
                    session_id=session_id,
                    cue_index=target.index,
                    before_cue=before_snapshot,
                    after_cue=target,
                    instruction=instruction or "手动修改假名注音",
                    discussion=discussion_dicts,
                    provider="manual",
                )
                feedback_logged = True
            except Exception:
                pass
            return RecomputeCueResponse(
                cue=target,
                cache_saved=bool(saved_cache_path),
                provider="manual",
                feedback_logged=feedback_logged,
            )

    updated_cue, provider = await recompute_single_cue(
        rec.data.cues,
        target.index,
        language=rec.data.language,
        instruction=instruction,
        discussion=discussion_dicts,
    )
    saved_cache_path = _persist_session_cache(rec, rec.data)
    session_store.update_data(
        session_id,
        rec.data,
        cache_path=saved_cache_path,
    )

    feedback_logged = False
    if should_log_feedback:
        try:
            rule_feedback_store.record(
                language=rec.data.language,
                session_id=session_id,
                cue_index=target.index,
                before_cue=before_snapshot,
                after_cue=updated_cue,
                instruction=instruction,
                discussion=discussion_dicts,
                provider=provider,
            )
            feedback_logged = True
        except Exception:
            pass

    return RecomputeCueResponse(
        cue=updated_cue,
        cache_saved=bool(saved_cache_path),
        provider=provider,
        feedback_logged=feedback_logged,
    )


@router.post(
    "/sessions/{session_id}/cues/{cue_index}/propose-patch",
    response_model=ProposeCuePatchResponse,
)
async def propose_session_cue_patch(
    session_id: str,
    cue_index: int,
    req: ProposeCuePatchRequest,
) -> ProposeCuePatchResponse:
    rec = session_store.get(session_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")

    pos = _resolve_cue_position(rec.data.cues, cue_index)
    if pos < 0 or pos >= len(rec.data.cues):
        raise HTTPException(status_code=404, detail=f"Cue {cue_index} not found")

    target = rec.data.cues[pos]
    discussion_dicts = [m.model_dump() for m in (req.discussion or [])]
    ops, provider = await propose_surgical_cue_patch(
        rec.data.cues,
        target.index,
        language=rec.data.language,
        discussion=discussion_dicts,
        instruction=(req.instruction or "").strip(),
    )
    return ProposeCuePatchResponse(
        cue_index=target.index,
        provider=provider,
        ops=ops,
    )


@router.patch(
    "/sessions/{session_id}/cues/{cue_index}",
    response_model=RecomputeCueResponse,
)
async def direct_update_session_cue(
    session_id: str,
    cue_index: int,
    req: DirectUpdateCueRequest,
) -> RecomputeCueResponse:
    rec = session_store.get(session_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")

    pos = _resolve_cue_position(rec.data.cues, cue_index)
    if pos < 0 or pos >= len(rec.data.cues):
        raise HTTPException(status_code=404, detail=f"Cue {cue_index} not found")

    target = rec.data.cues[pos]
    before_snapshot = target.model_copy(deep=True)
    lang = rec.data.language

    if req.text is not None and req.text.strip():
        new_text = req.text.strip()
        if new_text != target.text:
            target.text = new_text
            if req.tokens is None:
                target.tokens = tokenize_text(target.text, language=lang)

    if req.translation is not None:
        target.translation = req.translation.strip()

    if req.tokens is not None:
        joined = "".join(t.surface for t in req.tokens)
        if joined != target.text:
            raise HTTPException(
                status_code=400,
                detail="tokens surface concatenation does not match cue text",
            )
        target.tokens = [
            RubyToken(
                surface=t.surface,
                reading=(
                    katakana_to_hiragana(t.reading.strip())
                    if lang == "ja" and has_kanji(t.surface)
                    else ""
                ),
            )
            for t in req.tokens
            if t.surface
        ]

    if req.phrases is not None:
        raw_phrases: list[dict[str, Any]] = []
        for p in req.phrases:
            surf = p.surface.strip()
            if not surf or surf not in target.text:
                continue
            raw_phrases.append(
                {
                    "surface": surf,
                    "char_start": p.char_start,
                    "char_end": p.char_end,
                    "reading": p.reading,
                    "meaning_zh": p.meaning_zh.strip() or "重点表达",
                    "note": p.note.strip(),
                }
            )
        target.phrases = align_and_validate_phrases(
            target.text, raw_phrases, language=lang
        )

    target.line_hash = cache_line_hash(lang, target.text)
    saved_cache_path = _persist_session_cache(rec, rec.data)
    session_store.update_data(
        session_id,
        rec.data,
        cache_path=saved_cache_path,
    )

    source_label = (req.source_label or "manual").strip() or "manual"
    feedback_logged = False
    try:
        rule_feedback_store.record(
            language=lang,
            session_id=session_id,
            cue_index=target.index,
            before_cue=before_snapshot,
            after_cue=target,
            instruction=f"直接编辑 ({source_label})",
            discussion=[],
            provider=source_label,
        )
        feedback_logged = True
    except Exception:
        pass

    return RecomputeCueResponse(
        cue=target,
        cache_saved=bool(saved_cache_path),
        provider=source_label,
        feedback_logged=feedback_logged,
    )


@router.post("/ai/recompute-cue", response_model=RecomputeCueResponse)
async def recompute_cue_stateless(
    req: StatelessRecomputeCueRequest,
) -> RecomputeCueResponse:
    # If session_id is supplied and exists in session_store, delegate & save cache
    if req.session_id:
        rec = session_store.get(req.session_id)
        if rec and rec.data.cues:
            pos = _resolve_cue_position(rec.data.cues, req.cue_index)
            target = rec.data.cues[pos]
            if req.text is not None:
                target.text = req.text
            if req.translation is not None:
                target.translation = req.translation
            updated_cue, provider = await recompute_single_cue(
                rec.data.cues,
                target.index,
                language=rec.data.language,
            )
            saved_path = _persist_session_cache(rec, rec.data)
            session_store.update_data(req.session_id, rec.data, cache_path=saved_path)
            return RecomputeCueResponse(
                cue=updated_cue,
                cache_saved=bool(saved_path),
                provider=provider,
            )

    cues_list: list[Cue] = []
    if req.cues:
        cues_list = [c.model_copy(deep=True) for c in req.cues]
    elif req.cues_window:
        cues_list = [c.model_copy(deep=True) for c in req.cues_window]
    elif req.cue is not None:
        cues_list = [req.cue.model_copy(deep=True)]
    elif req.text is not None:
        cues_list = [
            Cue(
                index=req.cue_index,
                start_ms=0,
                end_ms=3000,
                text=req.text,
                translation=req.translation or "",
            )
        ]

    if not cues_list:
        raise HTTPException(
            status_code=400,
            detail="Either cues/cues_window, cue, or text must be provided",
        )

    pos = _resolve_cue_position(cues_list, req.cue_index)
    target = cues_list[pos]
    if req.text is not None:
        target.text = req.text
    if req.translation is not None:
        target.translation = req.translation

    updated_cue, provider = await recompute_single_cue(
        cues_list,
        target.index,
        language=req.language,
        instruction=(req.instruction or "").strip(),
        discussion=req.discussion,
    )
    feedback_logged = False
    if req.record_feedback or req.instruction or req.discussion:
        try:
            rule_feedback_store.record(
                language=req.language,
                session_id=req.session_id,
                cue_index=target.index,
                before_cue=target,
                after_cue=updated_cue,
                instruction=(req.instruction or "").strip(),
                discussion=req.discussion,
                provider=provider,
            )
            feedback_logged = True
        except Exception:
            pass
    return RecomputeCueResponse(
        cue=updated_cue,
        cache_saved=False,
        provider=provider,
        feedback_logged=feedback_logged,
    )


@router.post("/ai/ask")
async def ask_ai_stream(req: AskAIRequest) -> StreamingResponse:
    prompt, current_cue, _window = build_ask_context_prompt(req)
    search_mode = (req.web_search or "auto").strip().lower()
    if search_mode not in ("auto", "on", "off"):
        search_mode = "auto"

    async def _sse_generator() -> AsyncIterator[str]:
        used_provider = "heuristic"
        collected: list[str] = []
        search_outcome = WebSearchOutcome()
        try:
            final_prompt = prompt
            if settings.web_search_enabled and search_mode != "off":
                if search_mode == "on" or should_search(req.question, "auto"):
                    yield f"data: {json.dumps({'search': {'status': 'running'}}, ensure_ascii=False)}\n\n"
                    search_outcome = await search_web(req.question)
                    if search_outcome.used:
                        final_prompt, _cue2, _win2 = build_ask_context_prompt(
                            req,
                            search_block=format_search_block(search_outcome),
                        )
                        yield f"data: {json.dumps({'search': {'status': 'done', **search_outcome.to_dict()}}, ensure_ascii=False)}\n\n"
                    else:
                        yield f"data: {json.dumps({'search': {'status': 'failed', 'message': search_outcome.error}}, ensure_ascii=False)}\n\n"

            async for delta, provider in ai_router.stream_ask(
                prompt=final_prompt,
                system_prompt=_ASK_SYSTEM_PROMPT,
                timeout=60.0,
            ):
                used_provider = provider
                if delta:
                    collected.append(delta)
                    yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"
        except Exception as exc:
            err_delta = f"\n[本地提示：连接异常，已切换离线解析 ({exc})]"
            yield f"data: {json.dumps({'delta': err_delta}, ensure_ascii=False)}\n\n"

        yield f"data: {json.dumps({'done': True, 'provider': used_provider}, ensure_ascii=False)}\n\n"

        # Log ai_ask event asynchronously without blocking stream completion
        try:
            await asyncio.to_thread(
                study_logger.log_event,
                StudyEventRequest(
                    event_type="ai_ask",
                    session_id=req.session_id,
                    language=req.language,
                    surface=req.selection_surface,
                    meaning=req.selection_meaning,
                    cue_text=current_cue.text if current_cue else "",
                    payload={
                        "question": req.question,
                        "cue_index": req.cue_index,
                        "provider": used_provider,
                        "answer_preview": "".join(collected)[:300],
                        "web_search": search_outcome.used,
                        "search_sources": len(search_outcome.sources),
                    },
                ),
            )
        except Exception:
            pass

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/tts")
async def synthesize_tts(
    text: str = Query(..., min_length=1, max_length=600),
    lang: Language = Query(default="ja"),
    rate: float = Query(default=1.0, ge=0.5, le=2.0),
) -> FileResponse:
    clean_text = text.strip()
    if not clean_text:
        raise HTTPException(status_code=400, detail="text must not be empty")

    voice = "ja-JP-NanamiNeural" if lang == "ja" else "en-US-AvaMultilingualNeural"
    pct = round((rate - 1.0) * 100)
    rate_str = f"{pct:+d}%"

    key_payload = f"v1|{voice}|{rate_str}|{clean_text}"
    sha256_hex = hashlib.sha256(key_payload.encode("utf-8")).hexdigest()
    tts_dir = settings.data_dir / "tts_cache"
    tts_dir.mkdir(parents=True, exist_ok=True)
    cache_fp = tts_dir / f"{sha256_hex}.mp3"

    if cache_fp.exists() and cache_fp.stat().st_size > 100:
        return FileResponse(cache_fp, media_type="audio/mpeg")

    tmp_fp = tts_dir / f"{sha256_hex}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        import edge_tts

        await edge_tts.Communicate(
            text=clean_text,
            voice=voice,
            rate=rate_str,
        ).save(str(tmp_fp))
        if not tmp_fp.exists() or tmp_fp.stat().st_size <= 100:
            raise RuntimeError("generated audio file is empty")
        os.replace(tmp_fp, cache_fp)
        return FileResponse(cache_fp, media_type="audio/mpeg")
    except Exception as exc:
        try:
            if tmp_fp.exists():
                tmp_fp.unlink()
        except Exception:
            pass
        raise HTTPException(status_code=503, detail=f"TTS unavailable: {exc}") from exc
