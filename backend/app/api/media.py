from __future__ import annotations

import asyncio
import mimetypes
import re
from pathlib import Path
from typing import AsyncIterator, Iterator

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from app.media.online_source import _bili_headers, resolve_bilibili_playurl
from app.media.pipeline import MediaPipelineError, prepare_playable_media
from app.session_store import session_store

router = APIRouter(prefix="/api", tags=["media"])

_CHUNK_SIZE = 256 * 1024  # 256 KiB chunks for smooth desktop & Safari seeking
_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$", re.IGNORECASE)

_MIME_OVERRIDES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
}


def _guess_media_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in _MIME_OVERRIDES:
        return _MIME_OVERRIDES[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _iter_file_range(path: Path, start: int, length: int) -> Iterator[bytes]:
    remaining = length
    with path.open("rb") as fp:
        fp.seek(start)
        while remaining > 0:
            read_size = min(_CHUNK_SIZE, remaining)
            chunk = fp.read(read_size)
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _parse_byte_range(range_header: str, file_size: int) -> tuple[int, int]:
    """Parse HTTP Range header ('bytes=start-end', 'bytes=start-', 'bytes=-suffix')."""
    # Take first range if multi-range is sent
    first_part = range_header.strip().split(",")[0].strip()
    if not first_part.lower().startswith("bytes="):
        first_part = f"bytes={first_part}"

    match = _RANGE_RE.match(first_part)
    if not match or file_size <= 0:
        raise ValueError("Invalid Range header")

    start_str, end_str = match.group(1), match.group(2)
    if not start_str and not end_str:
        raise ValueError("Empty byte range")

    if not start_str:
        # Suffix range: bytes=-500
        suffix_len = int(end_str)
        if suffix_len <= 0:
            raise ValueError("Invalid suffix length")
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else (file_size - 1)
        end = min(end, file_size - 1)

    if start < 0 or start >= file_size or start > end:
        raise ValueError("Range Not Satisfiable")

    return start, end


async def _proxy_bilibili_stream(
    stream_url: str, range_header: str | None, method: str
) -> Response:
    req_headers = _bili_headers()
    if range_header:
        req_headers["Range"] = range_header

    client = httpx.AsyncClient(timeout=30.0, follow_redirects=True)
    req = client.build_request(method, stream_url, headers=req_headers)
    upstream = await client.send(req, stream=True)

    if upstream.status_code >= 400:
        await upstream.aclose()
        await client.aclose()
        raise HTTPException(status_code=502, detail="B 站在线视频流暂不可用")

    resp_headers: dict[str, str] = {"Accept-Ranges": "bytes"}
    for h_name in ("content-range", "content-length", "content-type"):
        val = upstream.headers.get(h_name)
        if val:
            resp_headers[h_name] = val
    media_type = resp_headers.get("content-type", "video/mp4")

    if method == "HEAD":
        status = upstream.status_code
        await upstream.aclose()
        await client.aclose()
        return Response(status_code=status, headers=resp_headers, media_type=media_type)

    async def _iter_upstream() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_bytes(_CHUNK_SIZE):
                if chunk:
                    yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        _iter_upstream(),
        status_code=upstream.status_code,
        headers=resp_headers,
        media_type=media_type,
    )


@router.api_route("/media/{session_id}", methods=["GET", "HEAD"])
async def stream_session_media(session_id: str, request: Request) -> Response:
    rec = session_store.get(session_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"未找到会话: {session_id}")

    # If local file is not yet archived on disk, live-proxy Bilibili progressive stream!
    local_exists = bool(rec.video_path and Path(rec.video_path).exists() and Path(rec.video_path).stat().st_size > 1024)
    if not local_exists and rec.data.source_video.startswith("bilibili://"):
        parts = rec.data.source_video.replace("bilibili://", "").split("/")
        if len(parts) >= 2 and parts[1].isdigit():
            stream_url = resolve_bilibili_playurl(parts[0], int(parts[1]))
            if stream_url:
                return await _proxy_bilibili_stream(
                    stream_url, request.headers.get("range"), request.method
                )

    if not rec.video_path:
        raise HTTPException(status_code=404, detail="当前会话未绑定本地视频文件。")

    try:
        # Off the event loop: a first-time MKV remux may take many seconds and must not
        # freeze every other API request (health checks, subtitles, bookmarks…).
        playable_path, _warnings = await asyncio.to_thread(
            prepare_playable_media, rec.video_path
        )
    except MediaPipelineError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if not playable_path.exists() or not playable_path.is_file():
        raise HTTPException(status_code=404, detail="媒体文件不存在或已被移除。")

    file_size = playable_path.stat().st_size
    content_type = _guess_media_type(playable_path)
    range_header = request.headers.get("range")

    if not range_header:
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(file_size),
            "Content-Type": content_type,
        }
        if request.method == "HEAD":
            return Response(status_code=200, headers=headers, media_type=content_type)
        return StreamingResponse(
            _iter_file_range(playable_path, 0, file_size),
            status_code=200,
            headers=headers,
            media_type=content_type,
        )

    try:
        start, end = _parse_byte_range(range_header, file_size)
    except ValueError:
        return Response(
            status_code=416,
            headers={
                "Content-Range": f"bytes */{file_size}",
                "Accept-Ranges": "bytes",
            },
        )

    content_length = end - start + 1
    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(content_length),
        "Content-Type": content_type,
    }

    if request.method == "HEAD":
        return Response(status_code=206, headers=headers, media_type=content_type)

    return StreamingResponse(
        _iter_file_range(playable_path, start, content_length),
        status_code=206,
        headers=headers,
        media_type=content_type,
    )
