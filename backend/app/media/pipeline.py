from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import statistics
import subprocess
import threading
import uuid
from collections import Counter
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from app.cache.manager import (
    cache_manager,
    companion_cache_path,
    compute_line_hash,
    compute_subtitle_sha256,
    merge_preserved_cues,
)
from app.config import settings
from app.schemas import (
    AlignPreviewPair,
    AlignSubtitleRequest,
    AlignSubtitleResponse,
    Cue,
    EchoCacheV1,
    Language,
    MediaLibraryItem,
    SessionDetailResponse,
    SourceKind,
    SubtitleTrackInfo,
    TranscribeCorrection,
    TranscribeRequest,
    TranscribeResponse,
)
from app.session_store import SessionRecord, session_store, utc_now_iso
from app.subtitles.parser import detect_language, parse_subtitle_file

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".ts", ".flv"}
SUBTITLE_EXTENSIONS = {".ass", ".ssa", ".srt", ".vtt", ".lrc"}
NATIVE_BROWSER_VIDEO_EXTS = {".mp4", ".webm", ".m4v", ".mov"}
BITMAP_SUBTITLE_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub", "pgssub"}
# Audio codecs that can be stream-copied into MP4 and decoded by Edge/WebView2 & Chromium.
MP4_COPY_AUDIO_CODECS = {"aac", "mp3", "ac3", "eac3"}

# One MKV -> MP4 remux at a time: avoids piling up ffmpeg processes on slow disks.
_REMUX_LOCK = threading.Lock()

ALLOWED_URL_DOMAINS = (
    "bilibili.com",
    "b23.tv",
    "youtube.com",
    "youtu.be",
)

_EPISODE_RE = re.compile(
    r"(?:S\d{1,2}E\d{1,3}|EP?\s?\d{1,3}|第\s?\d{1,3}\s?[話话集]|\[(\d{1,3})\])",
    re.IGNORECASE,
)
_KATAKANA_TERM_RE = re.compile(r"[\u30a1-\u30fa\u30fc]{3,}")
_CJK_TERM_RE = re.compile(r"[\u4e00-\u9fff]{2,6}")
_CAP_WORD_RE = re.compile(r"\b[A-Z][a-zA-Z]{2,}\b")

_WHISPER_MODEL_CACHE: dict[tuple[str, str], Any] = {}
_TRANSCRIBE_PROGRESS: dict[str, dict[str, Any]] = {}


def get_transcribe_progress() -> dict[str, Any]:
    return dict(_TRANSCRIBE_PROGRESS.get("current") or {"active": False, "progress": 0.0, "cues": 0, "detail": ""})


def _set_transcribe_progress(active: bool, progress: float, cues: int = 0, detail: str = "") -> None:
    _TRANSCRIBE_PROGRESS["current"] = {
        "active": active,
        "progress": round(max(0.0, min(1.0, progress)), 3),
        "cues": cues,
        "detail": detail,
    }


class MediaPipelineError(Exception):
    """Domain error carrying HTTP status_code and user-facing Chinese message."""

    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _run_hidden(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
    """
    Run a console tool (ffmpeg / ffprobe / ffsubsync / yt-dlp) without popping up a
    terminal window. The desktop app runs under pythonw.exe (no console), so any
    console child process would otherwise get its own visible black window on Windows.
    """
    kwargs.setdefault("stdin", subprocess.DEVNULL)
    kwargs.setdefault("capture_output", True)
    flags = int(kwargs.get("creationflags") or 0)
    if os.name == "nt":
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if flags:
        kwargs["creationflags"] = flags
    return subprocess.run(cmd, **kwargs)


def _subtitle_sort_key(sub_path: Path, video_stem: str) -> tuple[int, int, str]:
    ext_Order = {".ass": 0, ".ssa": 1, ".srt": 2, ".vtt": 3, ".lrc": 4}
    ext_rank = ext_Order.get(sub_path.suffix.lower(), 9)
    exact_stem = 0 if sub_path.stem.lower() == video_stem.lower() else 1
    return (ext_rank, exact_stem, sub_path.name.lower())


def discover_companion_files(video_path: str | Path) -> tuple[list[Path], Optional[Path]]:
    """
    Given a video path, scan its directory for matching external subtitles
    (e.g. EP01.ass, EP01.jp_sc.ass, EP01.srt) and companion .echo.cache.json.
    """
    vp = Path(video_path)
    parent = vp.parent
    if not parent.exists() or not parent.is_dir():
        return [], None

    stem_lower = vp.stem.lower()
    matched_subs: list[Path] = []
    found_cache: Optional[Path] = None

    exact_cache = companion_cache_path(str(vp))
    if exact_cache is not None and exact_cache.exists() and exact_cache.is_file():
        found_cache = exact_cache.resolve()

    for entry in parent.iterdir():
        if not entry.is_file():
            continue
        name_lower = entry.name.lower()

        if name_lower.endswith(".echo.cache.json"):
            prefix = name_lower[: -len(".echo.cache.json")]
            if found_cache is None and (
                prefix == stem_lower or prefix.startswith(f"{stem_lower}.")
            ):
                found_cache = entry.resolve()
            continue

        if entry.suffix.lower() not in SUBTITLE_EXTENSIONS:
            continue

        entry_stem_lower = entry.stem.lower()
        if (
            entry_stem_lower == stem_lower
            or entry_stem_lower.startswith(f"{stem_lower}.")
            or entry_stem_lower.startswith(f"{stem_lower}_")
            or entry_stem_lower.startswith(f"{stem_lower}-")
            or stem_lower in entry_stem_lower
        ):
            matched_subs.append(entry.resolve())

    matched_subs.sort(key=lambda p: _subtitle_sort_key(p, vp.stem))
    return matched_subs, found_cache


def scan_media_library(media_root: Optional[Path] = None) -> list[MediaLibraryItem]:
    """Scan settings.media_root (and online downloads archive) for local videos and companion caches."""
    roots: list[Path] = [media_root] if media_root is not None else [
        settings.media_root,
        settings.data_dir / "downloads",
    ]

    items: list[MediaLibraryItem] = []
    seen_paths: set[str] = set()

    for root in roots:
        try:
            if not root.exists() or not root.is_dir():
                continue
        except OSError:
            continue

        for fp in sorted(root.rglob("*")):
            if not fp.is_file():
                continue
            if any(part.startswith(".") for part in fp.relative_to(root).parts):
                continue
            if fp.suffix.lower() not in VIDEO_EXTENSIONS:
                continue

            resolved_str = str(fp.resolve())
            if resolved_str in seen_paths:
                continue
            seen_paths.add(resolved_str)

            subs, cache_fp = discover_companion_files(fp)
            try:
                size_bytes = fp.stat().st_size
            except OSError:
                size_bytes = 0

            rel_parts = fp.relative_to(root).parts
            display_name = " / ".join(rel_parts) if len(rel_parts) > 1 else fp.name

            items.append(
                MediaLibraryItem(
                    name=display_name,
                    video_path=resolved_str,
                    size_bytes=size_bytes,
                    subtitle_paths=[str(s) for s in subs],
                    has_cache=cache_fp is not None,
                    cache_path=str(cache_fp) if cache_fp else None,
                )
            )

    # Sort prebaked/cached episodes first so ready-to-study shows appear at the top
    items.sort(key=lambda item: (not item.has_cache, item.name.lower()))
    return items


_FFMPEG_SUB_STREAM_RE = re.compile(
    r"Stream\s+#0:(\d+)(?:\[[^\]]*\])?(?:\(([^)]*)\))?:\s+Subtitle:\s+([A-Za-z0-9_]+)"
)


def probe_subtitle_tracks(video_path: str | Path) -> list[SubtitleTrackInfo]:
    """List embedded subtitle streams in a video container via ffprobe or ffmpeg -i fallback."""
    vp = Path(video_path)
    if not vp.exists() or not vp.is_file():
        raise MediaPipelineError(f"视频文件不存在: {video_path}", status_code=404)

    bins = settings.binaries()
    ffprobe_bin = bins.get("ffprobe")
    if not ffprobe_bin:
        ffmpeg_bin = bins.get("ffmpeg")
        if not ffmpeg_bin:
            raise MediaPipelineError(
                "本机未检测到 ffprobe / ffmpeg，无法探测视频内封字幕轨。",
                status_code=503,
            )
        proc_ff = _run_hidden(
            [ffmpeg_bin, "-nostdin", "-hide_banner", "-i", str(vp)],
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        stderr_txt = proc_ff.stderr or ""
        fallback_tracks: list[SubtitleTrackInfo] = []
        lines = stderr_txt.splitlines()
        for i, line in enumerate(lines):
            m = _FFMPEG_SUB_STREAM_RE.search(line)
            if not m:
                continue
            s_idx = int(m.group(1))
            s_lang = (m.group(2) or "").strip()
            s_codec = (m.group(3) or "").strip()
            s_title = ""
            # Check indented metadata title on subsequent lines
            for nxt in lines[i + 1 : i + 5]:
                if "Stream #" in nxt:
                    break
                tm = re.match(r"^\s*title\s*:\s*(.+)$", nxt, re.IGNORECASE)
                if tm:
                    s_title = tm.group(1).strip()
                    break
            fallback_tracks.append(
                SubtitleTrackInfo(
                    stream_index=s_idx,
                    codec=s_codec,
                    language=s_lang,
                    title=s_title,
                )
            )
        return fallback_tracks

    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "s",
        "-show_entries",
        "stream=index,codec_name:stream_tags=language,title",
        "-of",
        "json",
        str(vp),
    ]
    proc = _run_hidden(cmd, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        err_msg = (proc.stderr or "").strip() or "未知错误"
        raise MediaPipelineError(f"ffprobe 探测内封字幕轨失败: {err_msg}", status_code=400)

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaPipelineError(f"解析 ffprobe 输出失败: {exc}", status_code=500) from exc

    tracks: list[SubtitleTrackInfo] = []
    for stream in payload.get("streams", []):
        idx = stream.get("index")
        if idx is None:
            continue
        tags = stream.get("tags") or {}
        tracks.append(
            SubtitleTrackInfo(
                stream_index=int(idx),
                codec=str(stream.get("codec_name") or ""),
                language=str(tags.get("language") or ""),
                title=str(tags.get("title") or ""),
            )
        )

    return tracks


def extract_embedded_subtitle(
    video_path: str | Path, stream_index: Optional[int] = None
) -> Path:
    """Extract an embedded text subtitle track into settings.data_dir / 'uploads' without altering the video."""
    vp = Path(video_path).resolve()
    if not vp.exists() or not vp.is_file():
        raise MediaPipelineError(f"视频文件不存在: {video_path}", status_code=404)

    ffmpeg_bin = settings.binaries().get("ffmpeg")
    if not ffmpeg_bin:
        raise MediaPipelineError(
            "本机未检测到 ffmpeg，无法抽取内封软字幕。请安装 FFmpeg 并在 .env 中配置 FFMPEG_BIN。",
            status_code=503,
        )

    chosen_codec = ""
    if stream_index is None:
        if settings.binaries().get("ffprobe") or settings.binaries().get("ffmpeg"):
            tracks = probe_subtitle_tracks(vp)
            text_tracks = [
                t for t in tracks if t.codec.lower() not in BITMAP_SUBTITLE_CODECS
            ]
            if not text_tracks:
                raise MediaPipelineError("该视频不包含可提取的文本型内封软字幕轨。", status_code=404)
            # Prefer ASS/SSA or Japanese/English tracks
            preferred = next(
                (
                    t
                    for t in text_tracks
                    if t.codec.lower() in {"ass", "ssa"}
                    or t.language.lower().startswith(("ja", "jpn", "en"))
                ),
                text_tracks[0],
            )
            stream_index = preferred.stream_index
            chosen_codec = preferred.codec.lower()
            map_arg = f"0:{stream_index}"
        else:
            map_arg = "0:s:0"
    else:
        if settings.binaries().get("ffprobe"):
            tracks = probe_subtitle_tracks(vp)
            matched = next((t for t in tracks if t.stream_index == stream_index), None)
            if matched and matched.codec.lower() in BITMAP_SUBTITLE_CODECS:
                raise MediaPipelineError(
                    f"字幕轨 #{stream_index} 为图形字幕 ({matched.codec})，不支持直接文本抽取。",
                    status_code=400,
                )
            if matched:
                chosen_codec = matched.codec.lower()
        map_arg = f"0:{stream_index}"

    ext = ".ass" if chosen_codec in {"ass", "ssa"} else ".srt"
    uploads_dir = settings.data_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)

    stat = vp.stat()
    fingerprint = hashlib.sha256(
        f"{vp}:{stat.st_size}:{int(stat.st_mtime)}:{map_arg}".encode("utf-8")
    ).hexdigest()[:10]
    track_label = stream_index if stream_index is not None else "s0"
    out_path = uploads_dir / f"{vp.stem}.track_{track_label}_{fingerprint}{ext}"

    if out_path.exists() and out_path.stat().st_size > 0:
        return out_path

    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-i",
        str(vp),
        "-map",
        map_arg,
        str(out_path),
    ]
    proc = _run_hidden(cmd, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not out_path.exists() or out_path.stat().st_size == 0:
        if out_path.exists():
            out_path.unlink(missing_ok=True)
        err_msg = (proc.stderr or "").strip() or "未找到可用软字幕轨"
        raise MediaPipelineError(f"ffmpeg 抽取内封字幕失败: {err_msg}", status_code=400)

    return out_path


_AUDIO_STREAM_RE = re.compile(
    r"Stream\s+#\d+:\d+(?:\[[^\]]*\])?(?:\([^)]*\))?:\s+Audio:\s+([A-Za-z0-9_]+)"
)


def _remux_path_for(vp: Path) -> Path:
    remux_dir = settings.data_dir / "remux"
    remux_dir.mkdir(parents=True, exist_ok=True)
    stat = vp.stat()
    remux_hash = hashlib.sha256(
        f"{vp}:{stat.st_size}:{int(stat.st_mtime)}".encode("utf-8")
    ).hexdigest()[:14]
    return remux_dir / f"{remux_hash}.mp4"


def _remux_marker_path(remux_path: Path) -> Path:
    return remux_path.with_name(remux_path.name + ".ok")


def _remux_ready(remux_path: Path) -> bool:
    """
    Only trust a cached remux that was published by the atomic rename (marker written
    afterwards). Legacy/half-written files without a marker are re-built once instead of
    being served forever as a broken video.
    """
    try:
        return (
            remux_path.is_file()
            and remux_path.stat().st_size > 0
            and _remux_marker_path(remux_path).is_file()
        )
    except OSError:
        return False


def _probe_first_audio_codec(vp: Path) -> str:
    """Detect the first audio stream codec so compatible tracks can be stream-copied."""
    bins = settings.binaries()
    ffprobe_bin = bins.get("ffprobe")
    if ffprobe_bin:
        try:
            proc = _run_hidden(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=codec_name",
                    "-of",
                    "csv=p=0",
                    str(vp),
                ],
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode == 0:
                lines = [ln.strip().lower() for ln in (proc.stdout or "").splitlines() if ln.strip()]
                if lines:
                    return lines[0]
        except Exception:
            pass
    ffmpeg_bin = bins.get("ffmpeg")
    if ffmpeg_bin:
        try:
            proc = _run_hidden(
                [ffmpeg_bin, "-nostdin", "-hide_banner", "-i", str(vp)],
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            for line in (proc.stderr or proc.stdout or "").splitlines():
                m = _AUDIO_STREAM_RE.search(line)
                if m:
                    return m.group(1).lower()
        except Exception:
            pass
    return ""


def _remux_locked(vp: Path, remux_path: Path, ffmpeg_bin: str) -> tuple[Path, list[str]]:
    """
    Single-flight MKV -> MP4 remux.
    - Serialized by _REMUX_LOCK and re-checks the cache, so concurrent requests never run
      duplicate ffmpeg processes or write to the same output file.
    - Audio is stream-copied (no re-encode) when the codec is browser-safe; otherwise AAC.
    - Output is written to a private temp file and published via os.replace.
    """
    with _REMUX_LOCK:
        if _remux_ready(remux_path):
            return remux_path, []

        audio_codec = _probe_first_audio_codec(vp)
        audio_modes: list[str] = []
        if audio_codec in MP4_COPY_AUDIO_CODECS:
            audio_modes.append("copy")
        audio_modes.append("aac")

        tmp_path = remux_path.with_name(
            f".{remux_path.stem}.{uuid.uuid4().hex[:8]}.tmp.mp4"
        )
        last_err = ""
        try:
            for audio_mode in audio_modes:
                cmd = [
                    ffmpeg_bin,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(vp),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0?",
                    "-c:v",
                    "copy",
                    "-c:a",
                    audio_mode,
                    "-movflags",
                    "+faststart",
                    "-f",
                    "mp4",
                    str(tmp_path),
                ]
                proc = _run_hidden(cmd, text=True, encoding="utf-8", errors="replace")
                if proc.returncode == 0 and tmp_path.is_file() and tmp_path.stat().st_size > 0:
                    os.replace(tmp_path, remux_path)
                    try:
                        _remux_marker_path(remux_path).write_text("remux-v2", encoding="utf-8")
                    except OSError:
                        pass
                    return remux_path, []
                last_err = (proc.stderr or "").strip()[:160]
                tmp_path.unlink(missing_ok=True)
        except Exception as exc:
            last_err = str(exc)[:160]
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    return vp, [
        f"MKV 无损转封装 MP4 未成功（{last_err or '编码不兼容'}），已回退为原始文件流。"
    ]


def prepare_playable_media(video_path: str | Path) -> tuple[Path, list[str]]:
    """
    Prepare browser-streamable media file:
    - .mp4 / .webm / .m4v / .mov -> served directly
    - .mkv / others -> lossless video copy + browser-safe audio faststart remux into settings.data_dir / 'remux'
    """
    vp = Path(video_path).resolve()
    if not vp.exists() or not vp.is_file():
        raise MediaPipelineError(f"视频文件不存在: {video_path}", status_code=404)

    if vp.suffix.lower() in NATIVE_BROWSER_VIDEO_EXTS:
        return vp, []

    remux_path = _remux_path_for(vp)
    if _remux_ready(remux_path):
        return remux_path, []

    ffmpeg_bin = settings.binaries().get("ffmpeg")
    if not ffmpeg_bin:
        return vp, [
            f"当前视频为 {vp.suffix} 容器，本机未检测到 ffmpeg（可在 .env 中配置 FFMPEG_BIN），已直接提供原文件流，部分浏览器可能无法解码音视频。"
        ]

    return _remux_locked(vp, remux_path, ffmpeg_bin)


def _prepare_playable_media_quiet(video_path: str) -> None:
    try:
        prepare_playable_media(video_path)
    except Exception:
        pass


def schedule_playable_media(video_path: str | Path) -> list[str]:
    """
    Non-blocking variant used while loading / switching sessions: if the episode still needs
    MKV -> MP4 remuxing, start it in a background thread instead of making the session
    request wait for a full-episode copy. /api/media waits for completion when the video
    element actually requests the stream.
    """
    vp = Path(video_path).resolve()
    if not vp.exists() or not vp.is_file():
        raise MediaPipelineError(f"视频文件不存在: {video_path}", status_code=404)

    if vp.suffix.lower() in NATIVE_BROWSER_VIDEO_EXTS:
        return []

    try:
        remux_path = _remux_path_for(vp)
    except OSError:
        return []
    if _remux_ready(remux_path):
        return []

    ffmpeg_bin = settings.binaries().get("ffmpeg")
    if not ffmpeg_bin:
        return [
            f"当前视频为 {vp.suffix} 容器，本机未检测到 ffmpeg（可在 .env 中配置 FFMPEG_BIN），已直接提供原文件流，部分浏览器可能无法解码音视频。"
        ]

    threading.Thread(
        target=_prepare_playable_media_quiet,
        args=(str(vp),),
        name="koma-remux",
        daemon=True,
    ).start()
    return []


def try_populate_tokens(
    cues: list[Cue], language: Language, warnings: Optional[list[str]] = None
) -> list[Cue]:
    """Call app.nlp.tokenizer.populate_cues_tokens if available, degrading gracefully on ImportError."""
    if not cues:
        return cues

    missing = [c for c in cues if not c.tokens]
    if not missing:
        return cues

    try:
        from app.nlp.tokenizer import populate_cues_tokens  # type: ignore[import-not-found]
    except ImportError:
        return cues

    try:
        sig = inspect.signature(populate_cues_tokens)
        params = list(sig.parameters.values())
        accepts_lang = len(params) >= 2 or any(
            p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
            for p in params
        )
        result = populate_cues_tokens(missing, language) if accepts_lang else populate_cues_tokens(missing)
        if isinstance(result, list) and len(result) == len(missing):
            by_idx = {c.index: c for c in result}
            cues = [by_idx.get(c.index, c) for c in cues]
    except Exception as exc:
        if warnings is not None:
            warnings.append(f"基础分词初始化跳过: {exc}")

    return cues


def derive_title_and_episode(
    primary_path: Optional[str], fallback: str = "未命名剧集"
) -> tuple[str, str]:
    if not primary_path:
        return fallback, ""
    p = Path(primary_path)
    name = p.name
    if name.lower().endswith(".echo.cache.json"):
        stem = name[: -len(".echo.cache.json")]
        if Path(stem).suffix.lower() in VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS:
            stem = Path(stem).stem
    else:
        stem = p.stem

    ep_match = _EPISODE_RE.search(stem)
    episode = ep_match.group(0).strip("[] ") if ep_match else ""
    clean_stem = stem.replace("_", " ").strip()
    parent_name = p.parent.name.strip()
    generic_dirs = {"", ".", "media", "uploads", "downloads", "remux", "fixtures", "剧库"}
    if (
        parent_name
        and parent_name.lower() not in generic_dirs
        and parent_name not in clean_stem
    ):
        title = f"{parent_name} · {clean_stem}" if clean_stem else parent_name
    else:
        title = clean_stem or fallback
    return title, episode


def make_session_id(
    video_path: Optional[str],
    subtitle_path: Optional[str],
    cache_path: Optional[str] = None,
) -> str:
    anchor = ""
    for item in (video_path, subtitle_path, cache_path):
        if item and str(item).strip():
            try:
                anchor = str(Path(item).resolve())
            except OSError:
                anchor = str(item).strip()
            break
    if not anchor:
        anchor = uuid.uuid4().hex
    return hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:12]


def _is_enriched(data: EchoCacheV1) -> bool:
    return any(bool(c.phrases) for c in data.cues)


def _line_hashes_for(cues: list[Cue], language: str) -> list[str]:
    return [c.line_hash or compute_line_hash(language, c.text) for c in cues]


def load_or_build_session(
    *,
    video_path: Optional[str] = None,
    subtitle_path: Optional[str] = None,
    cache_path: Optional[str] = None,
    language: Optional[Language] = None,
    source_kind: SourceKind = "local",
    session_id_override: Optional[str] = None,
) -> SessionDetailResponse:
    """
    Unified loader used by /api/sessions/load, /api/sessions/upload, and /api/sources/url.
    Guarantees 100% cache hit with zero model/NLP re-runs when companion or indexed cache matches.
    """
    if not any([video_path, subtitle_path, cache_path]):
        raise MediaPipelineError("请至少提供视频路径、字幕路径或缓存文件路径之一。", status_code=400)

    resolved_video: Optional[str] = None
    if video_path:
        vp = Path(video_path)
        if not vp.exists() or not vp.is_file():
            raise MediaPipelineError(f"视频文件不存在: {video_path}", status_code=404)
        resolved_video = str(vp.resolve())

    resolved_sub: Optional[str] = None
    if subtitle_path:
        sp = Path(subtitle_path)
        if not sp.exists() or not sp.is_file():
            raise MediaPipelineError(f"字幕文件不存在: {subtitle_path}", status_code=404)
        resolved_sub = str(sp.resolve())

    resolved_explicit_cache: Optional[str] = None
    if cache_path:
        cp = Path(cache_path)
        if not cp.exists() or not cp.is_file():
            raise MediaPipelineError(f"缓存文件不存在: {cache_path}", status_code=404)
        resolved_explicit_cache = str(cp.resolve())

    warnings: list[str] = []

    user_explicit_subtitle = bool(resolved_sub)

    # Discover companion files if video_path is provided
    discovered_subs: list[Path] = []
    companion_cache_fp: Optional[Path] = None
    if resolved_video:
        discovered_subs, companion_cache_fp = discover_companion_files(resolved_video)
        if resolved_sub is None and discovered_subs:
            resolved_sub = str(discovered_subs[0])

    cache_hit = False
    final_data: Optional[EchoCacheV1] = None
    final_cache_path: Optional[Path] = None

    # 1. Explicit cache_path takes immediate precedence
    if resolved_explicit_cache:
        cached_obj, cached_fp = cache_manager.find_cached(
            video_path=resolved_video,
            explicit_cache_path=resolved_explicit_cache,
        )
        if cached_obj is not None:
            final_data = cached_obj
            final_cache_path = cached_fp
            cache_hit = True

    # 2. Companion .echo.cache.json next to video takes immediate precedence when user did NOT
    #    explicitly specify a custom subtitle override! Protects external prebaked caches
    #    (even when raw .ass/.srt files sit in the same folder with a different sha256 formula).
    if final_data is None and not user_explicit_subtitle and companion_cache_fp is not None:
        cached_obj, cached_fp = cache_manager.find_cached(
            video_path=resolved_video,
            explicit_cache_path=str(companion_cache_fp),
        )
        if cached_obj is not None and cached_obj.cues:
            final_data = cached_obj
            final_cache_path = cached_fp
            cache_hit = True

    # 2b. Also check companion cache next to subtitle_path if no video_path was given
    if final_data is None and resolved_video is None and resolved_sub:
        sub_comp = companion_cache_path(None, resolved_sub)
        if sub_comp is not None and sub_comp.exists():
            cached_obj, cached_fp = cache_manager.find_cached(
                explicit_cache_path=str(sub_comp),
            )
            if cached_obj is not None and cached_obj.cues:
                # Verify either matching sha or external prebake
                if "prebake" in (cached_obj.generated_by or "").lower():
                    final_data = cached_obj
                    final_cache_path = cached_fp
                    cache_hit = True

    # 3. If still no subtitle and no cache, try extracting embedded soft subtitle from video container
    if final_data is None and resolved_sub is None and resolved_video:
        vp_ext = Path(resolved_video).suffix.lower()
        if vp_ext in {".mkv", ".mp4", ".mov", ".webm"} and settings.binaries().get("ffmpeg"):
            try:
                extracted = extract_embedded_subtitle(resolved_video)
                resolved_sub = str(extracted.resolve())
            except MediaPipelineError as exc:
                warnings.append(f"未检测到外挂字幕，尝试提取内封软字幕未果: {exc.detail}")
        else:
            warnings.append("未找到伴生字幕或缓存文件，可上传外部字幕或运行生肉 AI 转写。")

    # 4. Parse subtitle & check cache hit (or partial line_hash merge!)
    if final_data is None and resolved_sub:
        parsed_cues, detected_lang = parse_subtitle_file(resolved_sub, language_hint=language)
        lang: Language = language or detected_lang
        sub_sha256 = compute_subtitle_sha256(parsed_cues, lang)

        # Check exact sha256 match (companion or cross-drive SQLite index)
        cached_obj, cached_fp = cache_manager.find_cached(
            video_path=resolved_video,
            subtitle_sha256=sub_sha256,
        )
        if cached_obj is not None:
            final_data = cached_obj
            final_cache_path = cached_fp
            cache_hit = True
        else:
            # Check if companion cache exists next to video:
            # - If all line_hashes match (e.g. previously aligned timestamps), reuse as cache_hit!
            # - If some lines were edited, reuse unchanged cues' tokens & phrases via merge_preserved_cues!
            existing_companion = (
                cache_manager.load_file(companion_cache_fp)
                if companion_cache_fp is not None
                else None
            )
            if existing_companion is not None:
                old_hashes = _line_hashes_for(existing_companion.cues, existing_companion.language)
                new_hashes = _line_hashes_for(parsed_cues, existing_companion.language)
                if old_hashes and old_hashes == new_hashes:
                    final_data = existing_companion
                    final_cache_path = companion_cache_fp
                    cache_hit = True
                else:
                    merged_cues, reused_n = merge_preserved_cues(existing_companion, parsed_cues)
                    if reused_n > 0:
                        warnings.append(
                            f"检测到字幕部分更新，已按单句指纹复用 {reused_n}/{len(merged_cues)} 句历史缓存。"
                        )
                    parsed_cues = merged_cues

            if final_data is None:
                parsed_cues = try_populate_tokens(parsed_cues, lang, warnings=warnings)
                for idx, c in enumerate(parsed_cues):
                    c.index = idx
                    c.line_hash = compute_line_hash(lang, c.text)

                final_data = EchoCacheV1(
                    schema_version="1.0",
                    language=lang,
                    source_video=Path(resolved_video).name if resolved_video else "",
                    source_subtitle=Path(resolved_sub).name if resolved_sub else "",
                    subtitle_sha256=sub_sha256,
                    time_offset_ms=0,
                    generated_by="echo-mvp-v1",
                    cues=parsed_cues,
                )
                target_cp = companion_cache_path(resolved_video, resolved_sub)
                final_cache_path = cache_manager.save(final_data, target_path=target_cp)
                cache_hit = False

    # 5. Video-only session fallback (no subtitle yet, awaiting user upload or Whisper transcribe)
    if final_data is None:
        lang = language or "ja"
        final_data = EchoCacheV1(
            schema_version="1.0",
            language=lang,
            source_video=Path(resolved_video).name if resolved_video else "",
            source_subtitle="",
            subtitle_sha256="",
            time_offset_ms=0,
            generated_by="echo-mvp-v1",
            cues=[],
        )

    sess_id = session_id_override or make_session_id(
        resolved_video, resolved_sub, str(final_cache_path) if final_cache_path else resolved_explicit_cache
    )
    title, episode = derive_title_and_episode(
        resolved_video or resolved_sub or resolved_explicit_cache
    )

    media_url: Optional[str] = None
    if resolved_video:
        warnings.extend(schedule_playable_media(resolved_video))
        media_url = f"/api/media/{sess_id}"

    enriched = _is_enriched(final_data)
    cache_path_str = str(final_cache_path) if final_cache_path else resolved_explicit_cache

    record = SessionRecord(
        session_id=sess_id,
        title=title,
        episode=episode,
        language=final_data.language,
        source_kind=source_kind,
        video_path=resolved_video,
        subtitle_path=resolved_sub,
        cache_path=cache_path_str,
        cache_hit=cache_hit,
        enriched=enriched,
        data=final_data,
        updated_at=utc_now_iso(),
    )
    session_store.upsert(record)

    return SessionDetailResponse(
        session_id=sess_id,
        title=title,
        episode=episode,
        media_url=media_url,
        source_kind=source_kind,
        cache_hit=cache_hit,
        enriched=enriched,
        cache_path=cache_path_str,
        warnings=warnings,
        data=final_data,
    )


def _format_srt_timestamp(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def _write_temp_srt(cues: list[Cue], path: Path) -> None:
    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        start_s = _format_srt_timestamp(cue.start_ms)
        end_s = _format_srt_timestamp(max(cue.start_ms + 50, cue.end_ms))
        # Single-line clean marker + text so cue count stays 1-to-1 after ffsubsync
        clean_line = " ".join(cue.text.splitlines()).strip() or "..."
        blocks.append(f"{idx}\n{start_s} --> {end_s}\n{clean_line}")
    path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def align_subtitles(req: AlignSubtitleRequest) -> AlignSubtitleResponse:
    """
    Align subtitle timestamps via manual offset or ffsubsync audio waveform VAD.
    Never modifies the user's original subtitle file.
    """
    existing_rec = session_store.get(req.session_id) if req.session_id else None

    video_path = req.video_path or (existing_rec.video_path if existing_rec else None)
    subtitle_path = req.subtitle_path or (existing_rec.subtitle_path if existing_rec else None)

    if video_path:
        vp = Path(video_path)
        if not vp.exists():
            if req.video_path:
                raise MediaPipelineError(f"视频文件不存在: {video_path}", status_code=404)
            video_path = None
        else:
            video_path = str(vp.resolve())

    if req.embedded_stream_index is not None:
        if not video_path:
            raise MediaPipelineError("抽取内封字幕需要提供有效的视频路径。", status_code=400)
        extracted = extract_embedded_subtitle(video_path, stream_index=req.embedded_stream_index)
        subtitle_path = str(extracted.resolve())

    # Resolve baseline cues
    lang: Language = req.language or (existing_rec.language if existing_rec else "ja")
    if subtitle_path and (req.subtitle_path or req.embedded_stream_index is not None or not existing_rec or not existing_rec.data.cues):
        sp = Path(subtitle_path)
        if not sp.exists():
            raise MediaPipelineError(f"字幕文件不存在: {subtitle_path}", status_code=404)
        subtitle_path = str(sp.resolve())
        base_cues, detected_lang = parse_subtitle_file(subtitle_path, language_hint=req.language)
        lang = req.language or detected_lang
        if existing_rec and existing_rec.data.cues:
            base_cues, _ = merge_preserved_cues(existing_rec.data, base_cues)
        base_cues = try_populate_tokens(base_cues, lang)
    elif existing_rec and existing_rec.data.cues:
        base_cues = [c.model_copy(deep=True) for c in existing_rec.data.cues]
    else:
        raise MediaPipelineError("未找到可对齐的字幕数据，请先选择或上传字幕文件。", status_code=400)

    total_cues = len(base_cues)
    if total_cues == 0:
        raise MediaPipelineError("字幕内容为空，无法执行时间轴对齐。", status_code=400)

    before_starts = [c.start_ms for c in base_cues]
    method = "none"
    confidence = 1.0
    aligned_count = 0
    time_offset_ms = 0

    if req.manual_offset_ms is not None:
        offset = int(req.manual_offset_ms)
        for c in base_cues:
            dur = max(50, c.end_ms - c.start_ms)
            new_start = max(0, c.start_ms + offset)
            new_end = max(new_start + 50, c.end_ms + offset)
            if new_start == 0 and c.start_ms + offset < 0:
                new_end = max(new_end, dur)
            c.start_ms = new_start
            c.end_ms = new_end
        time_offset_ms = offset
        aligned_count = total_cues
        confidence = 1.0
        method = "manual_offset"

    elif req.auto_align:
        ffsubsync_bin = settings.binaries().get("ffsubsync")
        if not ffsubsync_bin:
            method = "noop_missing_ffsubsync"
            confidence = 0.0
            aligned_count = 0
            time_offset_ms = 0
        elif not video_path:
            method = "noop_missing_video"
            confidence = 0.0
            aligned_count = 0
            time_offset_ms = 0
        else:
            uploads_dir = settings.data_dir / "uploads"
            uploads_dir.mkdir(parents=True, exist_ok=True)
            tag = uuid.uuid4().hex[:10]
            temp_in = uploads_dir / f"align_in_{tag}.srt"
            temp_out = uploads_dir / f"align_out_{tag}.srt"
            try:
                _write_temp_srt(base_cues, temp_in)
                cmd = [
                    ffsubsync_bin,
                    str(video_path),
                    "-i",
                    str(temp_in),
                    "-o",
                    str(temp_out),
                ]
                proc = _run_hidden(cmd, text=True, encoding="utf-8", errors="replace")
                if proc.returncode == 0 and temp_out.exists() and temp_out.stat().st_size > 0:
                    synced_cues, _ = parse_subtitle_file(temp_out, language_hint=lang)
                    if len(synced_cues) == total_cues:
                        deltas: list[int] = []
                        for orig_c, sync_c in zip(base_cues, synced_cues):
                            deltas.append(sync_c.start_ms - orig_c.start_ms)
                            orig_c.start_ms = max(0, sync_c.start_ms)
                            orig_c.end_ms = max(orig_c.start_ms + 50, sync_c.end_ms)
                        time_offset_ms = int(round(statistics.median(deltas))) if deltas else 0
                        aligned_count = total_cues
                        confidence = 0.92
                        method = "ffsubsync"
                    elif synced_cues:
                        # Fallback global median delta if cue count shifted slightly
                        sample_n = min(len(synced_cues), total_cues)
                        deltas = [
                            synced_cues[i].start_ms - base_cues[i].start_ms
                            for i in range(sample_n)
                        ]
                        median_offset = int(round(statistics.median(deltas)))
                        for c in base_cues:
                            dur = max(50, c.end_ms - c.start_ms)
                            c.start_ms = max(0, c.start_ms + median_offset)
                            c.end_ms = max(c.start_ms + 50, c.start_ms + dur)
                        time_offset_ms = median_offset
                        aligned_count = total_cues
                        confidence = 0.8
                        method = "ffsubsync"
                    else:
                        method = "ffsubsync_empty_fallback"
                        confidence = 0.0
                else:
                    method = "ffsubsync_failed_fallback"
                    confidence = 0.0
            finally:
                temp_in.unlink(missing_ok=True)
                temp_out.unlink(missing_ok=True)

    for idx, c in enumerate(base_cues):
        c.index = idx
        c.line_hash = c.line_hash or compute_line_hash(lang, c.text)

    preview_pairs = [
        AlignPreviewPair(
            index=i,
            before_ms=before_starts[i],
            after_ms=base_cues[i].start_ms,
            text=base_cues[i].text,
        )
        for i in range(min(5, total_cues))
    ]

    prev_offset = existing_rec.data.time_offset_ms if existing_rec else 0
    cumulative_offset = (
        prev_offset + time_offset_ms if req.manual_offset_ms is not None else time_offset_ms
    )

    preserved_source_video = (
        existing_rec.data.source_video
        if existing_rec and existing_rec.data.source_video.startswith(("bilibili://", "youtube:"))
        else (Path(video_path).name if video_path else (existing_rec.data.source_video if existing_rec else ""))
    )

    new_data = EchoCacheV1(
        schema_version="1.0",
        language=lang,
        source_video=preserved_source_video,
        source_subtitle=Path(subtitle_path).name if subtitle_path else (existing_rec.data.source_subtitle if existing_rec else ""),
        subtitle_sha256=compute_subtitle_sha256(base_cues, lang),
        time_offset_ms=cumulative_offset,
        generated_by="echo-mvp-v1",
        cues=base_cues,
    )

    target_cache = (
        Path(existing_rec.cache_path)
        if existing_rec and existing_rec.cache_path
        else companion_cache_path(video_path, subtitle_path)
    )
    saved_cache_path = cache_manager.save(new_data, target_path=target_cache)

    sess_id = req.session_id or make_session_id(video_path, subtitle_path, str(saved_cache_path))
    title, episode = (
        (existing_rec.title, existing_rec.episode)
        if existing_rec
        else derive_title_and_episode(video_path or subtitle_path)
    )
    source_kind = existing_rec.source_kind if existing_rec else "local"

    session_store.upsert(
        SessionRecord(
            session_id=sess_id,
            title=title,
            episode=episode,
            language=lang,
            source_kind=source_kind,
            video_path=video_path,
            subtitle_path=subtitle_path,
            cache_path=str(saved_cache_path),
            cache_hit=False,
            enriched=_is_enriched(new_data),
            data=new_data,
            updated_at=utc_now_iso(),
        )
    )

    return AlignSubtitleResponse(
        session_id=sess_id,
        time_offset_ms=time_offset_ms,
        aligned_cues=aligned_count,
        total_cues=total_cues,
        confidence=confidence,
        method=method,
        preview_pairs=preview_pairs,
        cache_path=str(saved_cache_path),
        data=new_data,
    )


def _can_use_whisper_cuda() -> bool:
    """Verify both CTranslate2 CUDA device and required cuBLAS/cuDNN DLLs are loadable before picking CUDA."""
    try:
        import ctranslate2  # type: ignore[import-not-found]

        if ctranslate2.get_cuda_device_count() <= 0:
            return False
        if os.name == "nt":
            import ctypes

            # Also register pip-installed nvidia/*/bin DLL directories if present in .venv
            site_nvidia = settings.backend_root / ".venv" / "Lib" / "site-packages" / "nvidia"
            if site_nvidia.exists():
                for bin_dir in site_nvidia.glob("*/bin"):
                    if bin_dir.is_dir():
                        try:
                            os.add_dll_directory(str(bin_dir.resolve()))
                        except OSError:
                            pass
            ctypes.WinDLL("cublas64_12.dll")
        return True
    except Exception:
        return False


def _patch_pyav_compat() -> None:
    """Ensure PyAV >= 17 (Cython extension that removed metadata_errors) stays compatible with faster-whisper."""
    try:
        import av  # type: ignore[import-not-found]

        orig_open = getattr(av, "open", None)
        if orig_open is None or getattr(orig_open, "_echo_patched", False):
            return

        def _compat_open(*args: Any, **kwargs: Any) -> Any:
            try:
                return orig_open(*args, **kwargs)
            except TypeError:
                kwargs.pop("metadata_errors", None)
                return orig_open(*args, **kwargs)

        setattr(_compat_open, "_echo_patched", True)
        av.open = _compat_open  # type: ignore[assignment]
    except Exception:
        pass


def _decode_audio_16k_float32(video_path: str) -> Any:
    """
    Fast native FFmpeg audio extraction to 16kHz mono float32 numpy array (handles MKV AC3/EAC3/DTS/AAC in <1s).
    Falls back to file path (via patched PyAV) if FFmpeg binary is unavailable.
    """
    ffmpeg_bin = settings.binaries().get("ffmpeg")
    if ffmpeg_bin:
        try:
            import numpy as np  # type: ignore[import-not-found]

            cmd = [
                ffmpeg_bin,
                "-nostdin",
                "-v",
                "error",
                "-i",
                video_path,
                "-vn",
                "-ac",
                "1",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "-",
            ]
            proc = _run_hidden(cmd, timeout=180.0)
            if proc.returncode == 0 and len(proc.stdout) > 320:
                return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        except Exception:
            pass
    _patch_pyav_compat()
    return video_path


def _get_or_load_whisper_model(WhisperModel: Any, force_cpu: bool = False) -> Any:
    raw_dev = (settings.whisper_device or "auto").strip().lower()
    if force_cpu or raw_dev == "cpu":
        actual_device = "cpu"
    elif raw_dev == "cuda":
        actual_device = "cuda" if _can_use_whisper_cuda() else "cpu"
    else:
        actual_device = "cuda" if _can_use_whisper_cuda() else "cpu"

    compute_type = "float16" if actual_device == "cuda" else "int8"
    model_key = (settings.whisper_model, f"{actual_device}:{compute_type}")
    if model_key not in _WHISPER_MODEL_CACHE:
        if not os.getenv("HF_ENDPOINT") and not os.getenv("HTTPS_PROXY"):
            os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
        cpu_threads = max(4, (os.cpu_count() or 8) - 2) if actual_device == "cpu" else 0
        try:
            _WHISPER_MODEL_CACHE[model_key] = WhisperModel(
                settings.whisper_model,
                device=actual_device,
                compute_type=compute_type,
                cpu_threads=cpu_threads,
            )
        except Exception as exc:
            if actual_device != "cpu":
                return _get_or_load_whisper_model(WhisperModel, force_cpu=True)
            raise MediaPipelineError(
                f"加载本地 Whisper 语音模型 ({settings.whisper_model}) 失败，请检查网络连接以完成首次模型下载：{exc}",
                status_code=502,
            ) from exc
    return _WHISPER_MODEL_CACHE[model_key]


def _extract_reference_glossary(ref_cues: list[Cue], language: Language) -> tuple[list[str], str]:
    counter: Counter[str] = Counter()
    for cue in ref_cues:
        if cue.speaker:
            counter[cue.speaker] += 5
        blob = f"{cue.text} {cue.translation}"
        if language == "ja":
            for m in _KATAKANA_TERM_RE.findall(blob):
                counter[m] += 2
            for m in _CJK_TERM_RE.findall(cue.text):
                counter[m] += 1
        else:
            for m in _CAP_WORD_RE.findall(blob):
                counter[m] += 2

    top_terms = [term for term, _cnt in counter.most_common(30)]
    if not top_terms:
        return [], ""

    if language == "ja":
        prompt = "登場人物・固有名詞: " + "、".join(top_terms)
    else:
        prompt = "Characters and glossary: " + ", ".join(top_terms)
    return top_terms, prompt


def transcribe_video(req: TranscribeRequest) -> TranscribeResponse:
    """
    Lazy-load faster_whisper to transcribe raw video without subtitles.
    Supports both local video files and online Bilibili/YouTube sessions!
    Optionally extracts glossary/character names from reference_subtitle_path.
    """
    existing_rec = session_store.get(req.session_id) if req.session_id else None
    video_path = req.video_path or (existing_rec.video_path if existing_rec else None)

    resolved_video: Optional[str] = None
    if video_path and Path(video_path).exists() and Path(video_path).is_file() and Path(video_path).stat().st_size > 1024:
        resolved_video = str(Path(video_path).resolve())
    elif existing_rec is not None and existing_rec.source_kind == "remote":
        from app.media.online_source import ensure_remote_media_file

        ensured_fp = ensure_remote_media_file(existing_rec)
        resolved_video = str(ensured_fp)
    elif video_path:
        raise MediaPipelineError(f"视频文件不存在: {video_path}", status_code=404)
    else:
        raise MediaPipelineError("转写需要提供有效的视频文件路径或在线会话（video_path 或 session_id）。", status_code=400)

    vp = Path(resolved_video)

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError as exc:
        raise MediaPipelineError(
            "本机未安装 faster-whisper，无法对无字幕生肉视频执行本地语音转写。请先安装 faster-whisper（pip install faster-whisper）或直接导入字幕文件。",
            status_code=503,
        ) from exc

    ref_cues: list[Cue] = []
    glossary_terms: list[str] = []
    initial_prompt = ""
    if req.reference_subtitle_path:
        ref_fp = Path(req.reference_subtitle_path)
        if not ref_fp.exists():
            raise MediaPipelineError(
                f"参考字幕文件不存在: {req.reference_subtitle_path}", status_code=404
            )
        ref_cues, _ = parse_subtitle_file(ref_fp, language_hint=req.language)
        glossary_terms, initial_prompt = _extract_reference_glossary(ref_cues, req.language)

    _set_transcribe_progress(True, 0.04, 0, "正在加载语音模型…")
    _patch_pyav_compat()
    whisper_model = _get_or_load_whisper_model(WhisperModel, force_cpu=False)

    _set_transcribe_progress(True, 0.08, 0, "正在提取 16kHz 音轨…")
    audio_source = _decode_audio_16k_float32(resolved_video)
    is_cpu = not _can_use_whisper_cuda() or (settings.whisper_device or "").lower() == "cpu"
    beam_sz = 1 if is_cpu else 3

    def _fmt_mmss(sec: float) -> str:
        s = max(0, int(sec))
        return f"{s // 60:02d}:{s % 60:02d}"

    cues: list[Cue] = []
    corrections: list[TranscribeCorrection] = []

    def _consume_segments(model_inst: Any) -> None:
        cues.clear()
        corrections.clear()
        segments_iter, info = model_inst.transcribe(
            audio_source,
            language=req.language,
            initial_prompt=initial_prompt or None,
            beam_size=beam_sz,
            vad_filter=True,
        )
        total_dur = float(getattr(info, "duration", 0.0) or 0.0)
        _set_transcribe_progress(True, 0.12, 0, "正在识别语音时间轴…")

        for seg in segments_iter:
            raw_text = (seg.text or "").strip()
            if not raw_text:
                continue
            start_ms = max(0, int(round(float(seg.start) * 1000)))
            end_ms = max(start_ms + 100, int(round(float(seg.end) * 1000)))

            matched_trans = ""
            corrected_text = raw_text

            if ref_cues:
                nearest = min(
                    ref_cues,
                    key=lambda rc: abs(rc.start_ms - start_ms),
                )
                if abs(nearest.start_ms - start_ms) <= 1500:
                    if nearest.translation:
                        matched_trans = nearest.translation
                    elif detect_language([nearest]) != req.language and nearest.text:
                        matched_trans = nearest.text

                if req.language == "en":
                    for term in glossary_terms:
                        pattern = re.compile(rf"\b{re.escape(term)}\b", re.IGNORECASE)
                        if pattern.search(corrected_text) and term not in corrected_text:
                            before = corrected_text
                            corrected_text = pattern.sub(term, corrected_text)
                            corrections.append(
                                TranscribeCorrection(
                                    from_text=before,
                                    to_text=corrected_text,
                                    note=f"参考字幕专有名词校准: {term}",
                                )
                            )

            cues.append(
                Cue(
                    index=len(cues),
                    start_ms=start_ms,
                    end_ms=end_ms,
                    text=corrected_text,
                    translation=matched_trans,
                    line_hash=compute_line_hash(req.language, corrected_text),
                )
            )
            if total_dur > 0:
                ratio = min(0.95, 0.12 + 0.83 * (float(seg.end) / total_dur))
                detail_str = f"已识别 {_fmt_mmss(float(seg.end))} / {_fmt_mmss(total_dur)} · {len(cues)} 句"
            else:
                ratio = min(0.92, 0.15 + len(cues) * 0.002)
                detail_str = f"已识别 {len(cues)} 句"
            _set_transcribe_progress(True, ratio, len(cues), detail_str)

    try:
        _consume_segments(whisper_model)
    except RuntimeError as exc:
        err_low = str(exc).lower()
        if any(k in err_low for k in ("cublas", "cudnn", "cuda", "dll", "out of memory")):
            whisper_model = _get_or_load_whisper_model(WhisperModel, force_cpu=True)
            _consume_segments(whisper_model)
        else:
            _set_transcribe_progress(False, 0.0, 0, "")
            raise MediaPipelineError(f"语音识别运行异常：{exc}", status_code=500) from exc
    except Exception as exc:
        _set_transcribe_progress(False, 0.0, 0, "")
        raise MediaPipelineError(f"无法解码或识别该视频音轨：{exc}", status_code=500) from exc

    _set_transcribe_progress(True, 0.97, len(cues), f"正在分词并写入缓存（共 {len(cues)} 句）…")

    preserved_source = (
        existing_rec.data.source_video
        if existing_rec and existing_rec.data.source_video.startswith(("bilibili://", "youtube:"))
        else vp.name
    )
    cues = try_populate_tokens(cues, req.language)
    data = EchoCacheV1(
        schema_version="1.0",
        language=req.language,
        source_video=preserved_source,
        source_subtitle="faster-whisper",
        subtitle_sha256=compute_subtitle_sha256(cues, req.language),
        time_offset_ms=0,
        generated_by=f"faster-whisper-{settings.whisper_model}",
        cues=cues,
    )

    target_cache = (
        Path(existing_rec.cache_path)
        if existing_rec and existing_rec.cache_path
        else companion_cache_path(resolved_video)
    )
    saved_cache_path = cache_manager.save(data, target_path=target_cache)

    sess_id = req.session_id or make_session_id(resolved_video, None, str(saved_cache_path))
    title, episode = (
        (existing_rec.title, existing_rec.episode)
        if existing_rec
        else derive_title_and_episode(resolved_video)
    )

    session_store.upsert(
        SessionRecord(
            session_id=sess_id,
            title=title,
            episode=episode,
            language=req.language,
            source_kind=existing_rec.source_kind if existing_rec else "local",
            video_path=resolved_video,
            subtitle_path=None,
            cache_path=str(saved_cache_path),
            cache_hit=False,
            enriched=False,
            data=data,
            updated_at=utc_now_iso(),
        )
    )

    _set_transcribe_progress(False, 1.0, len(cues), f"识别完成，共 {len(cues)} 句")
    return TranscribeResponse(
        session_id=sess_id,
        cue_count=len(cues),
        corrections=corrections,
        cache_path=str(saved_cache_path),
        data=data,
    )


def validate_supported_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise MediaPipelineError("链接不能为空。", status_code=400)

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise MediaPipelineError("请输入合法的 http/https 视频链接。", status_code=400)

    host = parsed.netloc.lower().split(":")[0]
    if not any(host == d or host.endswith(f".{d}") for d in ALLOWED_URL_DOMAINS):
        raise MediaPipelineError(
            "仅支持 Bilibili（bilibili.com / b23.tv）与 YouTube（youtube.com / youtu.be）链接。",
            status_code=400,
        )
    return cleaned


def download_url_source(
    url: str, language: Optional[Language] = None
) -> SessionDetailResponse:
    """Validate Bilibili / YouTube URL and download media + subtitles via yt-dlp."""
    valid_url = validate_supported_url(url)

    ytdlp_bin = settings.binaries().get("yt_dlp")
    if not ytdlp_bin:
        raise MediaPipelineError(
            "本机未检测到 yt-dlp，无法解析下载 Bilibili / YouTube 在线视频。请安装 yt-dlp 并在 .env 中配置 YTDLP_BIN。",
            status_code=503,
        )

    url_hash = hashlib.sha256(valid_url.encode("utf-8")).hexdigest()[:12]
    dl_dir = settings.data_dir / "downloads" / url_hash
    dl_dir.mkdir(parents=True, exist_ok=True)

    # Reuse already-downloaded files if present in dl_dir
    existing_videos = [
        p for p in dl_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    ]
    if not existing_videos:
        output_tpl = str(dl_dir / "%(title).80B.%(ext)s")
        cmd = [
            ytdlp_bin,
            "--no-playlist",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            "ja.*,en.*,zh.*,all",
            "-f",
            "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
            "--merge-output-format",
            "mp4",
            "-o",
            output_tpl,
            valid_url,
        ]
        proc = _run_hidden(cmd, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            err_msg = (proc.stderr or proc.stdout or "").strip()[:240]
            raise MediaPipelineError(f"yt-dlp 下载失败: {err_msg}", status_code=400)

        existing_videos = [
            p for p in dl_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
        ]
        if not existing_videos:
            raise MediaPipelineError("yt-dlp 执行完成但未找到下载后的视频文件。", status_code=500)

    video_fp = sorted(existing_videos, key=lambda p: p.stat().st_size, reverse=True)[0]
    sub_candidates = [
        p for p in dl_dir.iterdir() if p.is_file() and p.suffix.lower() in SUBTITLE_EXTENSIONS
    ]
    sub_candidates.sort(key=lambda p: _subtitle_sort_key(p, video_fp.stem))
    chosen_sub = str(sub_candidates[0].resolve()) if sub_candidates else None

    return load_or_build_session(
        video_path=str(video_fp.resolve()),
        subtitle_path=chosen_sub,
        language=language,
        source_kind="remote",
        session_id_override=f"url_{url_hash}",
    )
