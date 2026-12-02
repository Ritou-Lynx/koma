from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile

from app.ai.calibrator import translate_missing_cues
from app.cache.manager import cache_manager
from app.config import settings
from app.media.online_source import (
    delete_managed_session,
    get_collection_for_session,
    load_online_batch,
    load_online_source,
    probe_online_url,
)
from app.media.pipeline import (
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    MediaPipelineError,
    align_subtitles,
    get_transcribe_progress,
    load_or_build_session,
    prepare_playable_media,
    probe_subtitle_tracks,
    scan_media_library,
    transcribe_video,
)
from app.schemas import (
    AlignSubtitleRequest,
    AlignSubtitleResponse,
    BatchUrlSourceRequest,
    DeleteSessionResponse,
    Language,
    LoadSessionRequest,
    SessionDetailResponse,
    SessionsListResponse,
    SubtitleTrackInfo,
    TranscribeRequest,
    TranscribeResponse,
    UrlProbeRequest,
    UrlProbeResponse,
    UrlSourceRequest,
)
from app.api.articles import discover_external_markdown_articles, save_active_session_context
from app.session_store import session_store

router = APIRouter(prefix="/api", tags=["sources"])

_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_filename(filename: str, default_name: str) -> str:
    raw_name = Path(filename or default_name).name
    cleaned = _UNSAFE_FILENAME_RE.sub("_", raw_name).strip(" .")
    return cleaned or default_name


def _save_upload_file(upload: UploadFile, dest_dir: Path, default_name: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = _sanitize_filename(upload.filename or default_name, default_name)
    out_path = dest_dir / safe_name
    with out_path.open("wb") as out_f:
        shutil.copyfileobj(upload.file, out_f, length=1024 * 1024)
    return out_path.resolve()


@router.get("/sessions", response_model=SessionsListResponse)
def list_sessions() -> SessionsListResponse:
    discover_external_markdown_articles()
    return SessionsListResponse(
        recent_sessions=session_store.list_recent(limit=30),
        media_library=scan_media_library(),
    )


@router.get("/sessions/{session_id}", response_model=SessionDetailResponse)
def get_session_detail(session_id: str) -> SessionDetailResponse:
    rec = session_store.get(session_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"未找到会话: {session_id}")
    save_active_session_context(rec)

    warnings: list[str] = []
    media_url: Optional[str] = None
    if rec.video_path and Path(rec.video_path).exists():
        try:
            _playable, media_warnings = prepare_playable_media(rec.video_path)
            warnings.extend(media_warnings)
            media_url = f"/api/media/{rec.session_id}"
        except MediaPipelineError as exc:
            warnings.append(exc.detail)
    elif rec.data.source_video.startswith("youtube:"):
        media_url = rec.data.source_video
    elif rec.data.source_video.startswith("bilibili://"):
        media_url = f"/api/media/{rec.session_id}"

    col_title, siblings = (
        get_collection_for_session(rec.session_id, rec.video_path, rec.cache_path)
        if rec.source_kind == "remote"
        else ("", [])
    )

    return SessionDetailResponse(
        session_id=rec.session_id,
        title=rec.title,
        episode=rec.episode,
        media_url=media_url,
        source_kind=rec.source_kind,
        cache_hit=rec.cache_hit and bool(rec.data.cues),
        enriched=rec.enriched,
        cache_path=rec.cache_path,
        warnings=warnings,
        collection_title=col_title,
        siblings=siblings,
        data=rec.data,
    )


@router.delete("/sessions/{session_id}", response_model=DeleteSessionResponse)
def delete_session_route(
    session_id: str,
    scope: Literal["single", "collection"] = Query(default="single"),
) -> DeleteSessionResponse:
    return delete_managed_session(session_id=session_id, scope=scope)


@router.post("/sessions/load", response_model=SessionDetailResponse)
def load_session(req: LoadSessionRequest) -> SessionDetailResponse:
    try:
        return load_or_build_session(
            video_path=req.video_path,
            subtitle_path=req.subtitle_path,
            cache_path=req.cache_path,
            language=req.language,
            source_kind="local",
        )
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.post("/sessions/upload", response_model=SessionDetailResponse)
def upload_session(
    video_file: Optional[UploadFile] = File(default=None),
    video: Optional[UploadFile] = File(default=None),
    subtitle_file: Optional[UploadFile] = File(default=None),
    subtitle: Optional[UploadFile] = File(default=None),
    cache_file: Optional[UploadFile] = File(default=None),
    language: Optional[Language] = Form(default=None),
    auto_enrich: bool = Form(default=False),
) -> SessionDetailResponse:
    actual_video = video_file or video
    actual_subtitle = subtitle_file or subtitle
    if actual_video is None and actual_subtitle is None and cache_file is None:
        raise HTTPException(status_code=400, detail="请至少上传视频文件、字幕文件或缓存文件之一。")

    uploads_dir = settings.data_dir / "uploads"
    saved_video: Optional[str] = None
    saved_sub: Optional[str] = None
    saved_cache: Optional[str] = None

    try:
        if actual_video is not None and actual_video.filename:
            ext = Path(actual_video.filename).suffix.lower()
            if ext and ext not in VIDEO_EXTENSIONS:
                raise HTTPException(status_code=400, detail=f"不支持的视频格式: {ext}")
            saved_video = str(_save_upload_file(actual_video, uploads_dir, "uploaded_video.mp4"))

        if actual_subtitle is not None and actual_subtitle.filename:
            ext = Path(actual_subtitle.filename).suffix.lower()
            if ext and ext not in SUBTITLE_EXTENSIONS:
                raise HTTPException(status_code=400, detail=f"不支持的字幕格式: {ext}")
            saved_sub = str(_save_upload_file(actual_subtitle, uploads_dir, "uploaded_subtitle.srt"))

        if cache_file is not None and cache_file.filename:
            saved_cache = str(
                _save_upload_file(cache_file, uploads_dir, "uploaded.echo.cache.json")
            )

        _ = auto_enrich
        return load_or_build_session(
            video_path=saved_video,
            subtitle_path=saved_sub,
            cache_path=saved_cache,
            language=language,
            source_kind="local",
        )
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.get("/sources/tracks", response_model=list[SubtitleTrackInfo])
def list_source_tracks(
    video_path: Optional[str] = Query(default=None),
    session_id: Optional[str] = Query(default=None),
) -> list[SubtitleTrackInfo]:
    resolved_video = video_path
    if not resolved_video and session_id:
        rec = session_store.get(session_id)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"未找到会话: {session_id}")
        resolved_video = rec.video_path

    if not resolved_video:
        raise HTTPException(status_code=400, detail="请提供 video_path 或绑定了视频的 session_id。")

    try:
        return probe_subtitle_tracks(resolved_video)
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.post("/sources/url/probe", response_model=UrlProbeResponse)
def probe_url_source(req: UrlProbeRequest) -> UrlProbeResponse:
    try:
        return probe_online_url(req.url)
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.post("/sources/url", response_model=SessionDetailResponse)
def load_url_source(req: UrlSourceRequest) -> SessionDetailResponse:
    try:
        return load_online_source(req)
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.post("/sources/url/batch", response_model=SessionDetailResponse)
def load_url_batch_source(req: BatchUrlSourceRequest) -> SessionDetailResponse:
    try:
        return load_online_batch(req)
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.post("/subtitles/align", response_model=AlignSubtitleResponse)
def align_subtitle_route(req: AlignSubtitleRequest) -> AlignSubtitleResponse:
    try:
        return align_subtitles(req)
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.post("/subtitles/upload", response_model=AlignSubtitleResponse)
def upload_external_subtitle(
    subtitle_file: Optional[UploadFile] = File(default=None),
    subtitle: Optional[UploadFile] = File(default=None),
    file: Optional[UploadFile] = File(default=None),
    session_id: Optional[str] = Form(default=None),
    video_path: Optional[str] = Form(default=None),
    language: Optional[Language] = Form(default=None),
    auto_align: bool = Form(default=False),
    manual_offset_ms: Optional[int] = Form(default=None),
) -> AlignSubtitleResponse:
    actual_sub = subtitle_file or subtitle or file
    if actual_sub is None or not actual_sub.filename:
        raise HTTPException(status_code=400, detail="上传的字幕文件名不能为空。")

    ext = Path(actual_sub.filename).suffix.lower()
    if ext not in SUBTITLE_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的字幕格式 {ext}，仅支持 {', '.join(sorted(SUBTITLE_EXTENSIONS))}。",
        )

    uploads_dir = settings.data_dir / "uploads"
    saved_sub_path = _save_upload_file(actual_sub, uploads_dir, f"external{ext}")

    try:
        return align_subtitles(
            AlignSubtitleRequest(
                session_id=session_id,
                video_path=video_path,
                subtitle_path=str(saved_sub_path),
                language=language,
                auto_align=auto_align,
                manual_offset_ms=manual_offset_ms,
            )
        )
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc


@router.get("/subtitles/transcribe/progress")
def get_transcribe_progress_route() -> dict:
    return get_transcribe_progress()


@router.post("/subtitles/transcribe", response_model=TranscribeResponse)
async def transcribe_subtitle_route(req: TranscribeRequest) -> TranscribeResponse:
    try:
        # Return immediately once Whisper finishes & saves .echo.cache.json!
        # Users who also want AI Chinese translations can click TopBar's dedicated「补齐译文」button anytime.
        return await asyncio.to_thread(transcribe_video, req)
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败：{exc}") from exc
