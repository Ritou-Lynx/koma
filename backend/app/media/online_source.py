from __future__ import annotations

import html
import json
import os
import re
import shutil
import ssl
import subprocess
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from app.cache.manager import (
    cache_manager,
    compute_line_hash,
    compute_subtitle_sha256,
)
from app.config import settings
from app.media.pipeline import (
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    MediaPipelineError,
    try_populate_tokens,
    validate_supported_url,
)
from app.schemas import (
    BatchUrlSourceRequest,
    Cue,
    DeleteSessionResponse,
    EchoCacheV1,
    Language,
    OnlineEpisodeItem,
    SessionDetailResponse,
    UrlProbeResponse,
    UrlSourceRequest,
)
from app.session_store import SessionRecord, session_store, utc_now_iso
from app.subtitles.parser import detect_language, parse_subtitle_file

_BILI_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
}

_BVID_RE = re.compile(r"(BV[0-9A-Za-z]{10})")
_AVID_RE = re.compile(r"\bav(\d+)\b", re.IGNORECASE)
_YT_ID_RE = re.compile(
    r"(?:v=|youtu\.be/|youtube\.com/(?:embed|shorts)/)([A-Za-z0-9_-]{6,20})"
)
_UNSAFE_DIR_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')

# Cache resolved Bilibili CDN playurl briefly (CDN tokens expire after ~60-120 min)
_PLAYURL_CACHE: dict[str, tuple[float, str]] = {}
_ACTIVE_BG_DOWNLOADS: set[str] = set()
_CANCELLED_ITEMS: set[str] = set()
_CANCELLED_DIRS: set[str] = set()


def _bili_headers() -> dict[str, str]:
    headers = dict(_BILI_HEADERS)
    sess = settings.bilibili_sessdata.strip()
    if sess:
        cookie_val = sess if "SESSDATA=" in sess else f"SESSDATA={sess}"
        headers["Cookie"] = cookie_val
    return headers


def _resolve_youtube_proxy() -> Optional[str]:
    """Detect explicit proxy env var or Windows/OS system proxy (e.g. 127.0.0.1:7890) for YouTube."""
    for env_key in ("ECHO_YOUTUBE_PROXY", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        val = os.getenv(env_key, "").strip()
        if val:
            return val
    try:
        proxies = urllib.request.getproxies()
        return proxies.get("https") or proxies.get("http")
    except Exception:
        return None


def _lenient_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.options |= getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0)
    return ctx


def _safe_folder_name(raw: str, fallback: str = "online") -> str:
    cleaned = _UNSAFE_DIR_RE.sub("_", (raw or "").strip()).strip(" ._")
    return cleaned[:60] or fallback


def _downloads_root() -> Path:
    d = settings.data_dir / "downloads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cache_has_cues(cache_fp: Optional[Path]) -> bool:
    if not cache_fp or not cache_fp.exists():
        return False
    try:
        raw = json.loads(cache_fp.read_text(encoding="utf-8"))
        return bool(raw.get("cues"))
    except Exception:
        return False


def _is_item_archived(item_key: str) -> bool:
    v_fp, _s_fp, c_fp = _find_archived_item(item_key)
    return v_fp is not None or _cache_has_cues(c_fp)


def _save_collection_manifest(
    series_dir: Path,
    collection_title: str,
    platform: Literal["bilibili", "youtube"],
    episodes: list[OnlineEpisodeItem],
) -> None:
    if len(episodes) <= 1:
        return
    try:
        series_dir.mkdir(parents=True, exist_ok=True)
        manifest_fp = series_dir / "collection.json"
        payload = {
            "collection_title": collection_title,
            "platform": platform,
            "updated_at": utc_now_iso(),
            "episodes": [ep.model_dump() for ep in episodes],
        }
        manifest_fp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


def _load_manifest_file(manifest_fp: Path) -> tuple[str, list[OnlineEpisodeItem]]:
    try:
        raw = json.loads(manifest_fp.read_text(encoding="utf-8"))
        col_title = str(raw.get("collection_title") or "").strip()
        raw_eps = raw.get("episodes") or []
        eps: list[OnlineEpisodeItem] = []
        for item in raw_eps:
            ep = OnlineEpisodeItem.model_validate(item)
            ep.cached = _is_item_archived(ep.item_key)
            eps.append(ep)
        return col_title, eps
    except Exception:
        return "", []


def get_collection_for_session(
    session_id: str,
    video_path: Optional[str] = None,
    cache_path: Optional[str] = None,
) -> tuple[str, list[OnlineEpisodeItem]]:
    """Locate persisted collection.json siblings for a Bilibili or YouTube session."""
    candidate_dirs: list[Path] = []
    for p_str in (cache_path, video_path):
        if p_str:
            p = Path(p_str)
            if p.parent.exists():
                candidate_dirs.append(p.parent)

    for d in candidate_dirs:
        mf = d / "collection.json"
        if mf.exists():
            col_title, eps = _load_manifest_file(mf)
            if len(eps) > 1:
                return col_title, eps

    target_key = session_id.removeprefix("bili_")
    root = _downloads_root()
    for mf in root.glob("*/collection.json"):
        col_title, eps = _load_manifest_file(mf)
        if len(eps) > 1 and any(ep.item_key in (session_id, target_key) for ep in eps):
            return col_title, eps

    return "", []


def _find_archived_item(item_key: str) -> tuple[Optional[Path], Optional[Path], Optional[Path]]:
    """
    Search downloads/ for an archived item_key (<bvid>_<cid> or yt_<id>).
    Returns (video_path, subtitle_path, cache_path).
    """
    root = _downloads_root()
    found_video: Optional[Path] = None
    found_sub: Optional[Path] = None
    found_cache: Optional[Path] = None

    for fp in root.rglob(f"*{item_key}*"):
        if not fp.is_file():
            continue
        low = fp.name.lower()
        if low.endswith(".part"):
            continue
        if low.endswith(".echo.cache.json"):
            found_cache = fp.resolve()
        elif fp.suffix.lower() in VIDEO_EXTENSIONS and fp.stat().st_size > 1024:
            found_video = fp.resolve()
        elif fp.suffix.lower() in SUBTITLE_EXTENSIONS:
            found_sub = fp.resolve()

    return found_video, found_sub, found_cache


def _find_any_archived_for_bvid(bvid: str) -> list[OnlineEpisodeItem]:
    """Fallback archive lookup when a Bilibili video has been taken down (404/62002)."""
    root = _downloads_root()
    items: list[OnlineEpisodeItem] = []
    seen_keys: set[str] = set()

    for fp in sorted(root.rglob(f"*{bvid}*.echo.cache.json")):
        stem = fp.name[: -len(".echo.cache.json")]
        m = re.search(r"(BV[0-9A-Za-z]{10})_(\d+)", stem)
        cid_val = int(m.group(2)) if m else 0
        key = f"{bvid}_{cid_val}" if cid_val else bvid
        if key in seen_keys:
            continue
        seen_keys.add(key)
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            cues = raw.get("cues") or []
            dur_sec = int(round((cues[-1]["end_ms"] / 1000))) if cues else 0
        except Exception:
            dur_sec = 0
        items.append(
            OnlineEpisodeItem(
                index=len(items) + 1,
                item_key=key,
                title=fp.parent.name if fp.parent != root else stem,
                duration_sec=dur_sec,
                url=f"https://www.bilibili.com/video/{bvid}",
                bvid=bvid,
                cid=cid_val or None,
                page=len(items) + 1,
                cached=True,
            )
        )
    return items


def _detect_platform(url: str) -> Literal["bilibili", "youtube"]:
    host = (urlparse(url).netloc or "").lower()
    if "bilibili.com" in host or "b23.tv" in host:
        return "bilibili"
    return "youtube"


def _resolve_bilibili_url(url: str) -> tuple[Optional[str], Optional[int], int]:
    """Follow b23.tv short links if needed and return (bvid, aid, page_num)."""
    target = url.strip()
    parsed = urlparse(target)
    if "b23.tv" in parsed.netloc.lower():
        try:
            with httpx.Client(timeout=10.0, follow_redirects=True, headers=_bili_headers()) as client:
                resp = client.get(target)
                target = str(resp.url)
                parsed = urlparse(target)
        except Exception as exc:
            raise MediaPipelineError(f"解析 b23.tv 短链失败: {exc}", status_code=400) from exc

    qs = parse_qs(parsed.query)
    page_num = 1
    if "p" in qs:
        try:
            page_num = max(1, int(qs["p"][0]))
        except ValueError:
            page_num = 1

    m_bv = _BVID_RE.search(target)
    if m_bv:
        return m_bv.group(1), None, page_num

    m_av = _AVID_RE.search(target)
    if m_av:
        return None, int(m_av.group(1)), page_num

    return None, None, page_num


def probe_bilibili_url(url: str) -> UrlProbeResponse:
    bvid, aid, req_page = _resolve_bilibili_url(url)
    if not bvid and not aid:
        raise MediaPipelineError(
            "未能从 B 站链接中识别出 BV 号或 av 号（暂不支持需大会员鉴权的加密番剧 ss/ep 页直解，普通视频与合集请使用 BV 链接）。",
            status_code=400,
        )

    params: dict[str, Any] = {"bvid": bvid} if bvid else {"aid": aid}
    try:
        with httpx.Client(timeout=12.0, headers=_bili_headers()) as client:
            resp = client.get("https://api.bilibili.com/x/web-interface/view", params=params)
            body = resp.json()
    except Exception as exc:
        if bvid:
            archived = _find_any_archived_for_bvid(bvid)
            if archived:
                return UrlProbeResponse(
                    platform="bilibili",
                    collection_title=archived[0].title,
                    is_collection=len(archived) > 1,
                    selected_index=0,
                    episodes=archived,
                    expired=True,
                    warnings=["当前网络无法访问 B 站接口，已自动列出本机历史归档缓存。"],
                )
        raise MediaPipelineError(f"请求 B 站视频信息失败: {exc}", status_code=502) from exc

    if body.get("code") != 0 or not body.get("data"):
        # Video expired / deleted on Bilibili -> check local archive!
        if bvid:
            archived = _find_any_archived_for_bvid(bvid)
            if archived:
                return UrlProbeResponse(
                    platform="bilibili",
                    collection_title=archived[0].title,
                    is_collection=len(archived) > 1,
                    selected_index=0,
                    episodes=archived,
                    expired=True,
                    warnings=["原 B 站稿件已失效或下架，已自动切换至本机归档缓存。"],
                )
        msg = body.get("message") or "稿件已失效或不可访问"
        raise MediaPipelineError(f"B 站返回异常：{msg}", status_code=404)

    data = body["data"]
    real_bvid = str(data.get("bvid") or bvid or "")
    main_title = str(data.get("title") or real_bvid).strip()
    pages = data.get("pages") or []
    ugc_season = data.get("ugc_season")

    episodes: list[OnlineEpisodeItem] = []
    selected_idx = 0
    collection_title = main_title

    # Priority 1: Multi-part video (?p=1..N under the same BV)
    if len(pages) > 1:
        for idx, pg in enumerate(pages):
            pg_num = int(pg.get("page") or (idx + 1))
            cid = int(pg.get("cid") or 0)
            part_title = str(pg.get("part") or f"P{pg_num}").strip()
            item_key = f"{real_bvid}_{cid}"
            if pg_num == req_page:
                selected_idx = idx
            episodes.append(
                OnlineEpisodeItem(
                    index=pg_num,
                    item_key=item_key,
                    title=part_title,
                    duration_sec=int(pg.get("duration") or 0),
                    url=f"https://www.bilibili.com/video/{real_bvid}?p={pg_num}",
                    bvid=real_bvid,
                    cid=cid,
                    page=pg_num,
                    cached=_is_item_archived(item_key),
                )
            )
    # Priority 2: UP主合集 (ugc_season spanning multiple BVs)
    elif isinstance(ugc_season, dict) and ugc_season.get("sections"):
        collection_title = str(ugc_season.get("title") or main_title).strip()
        ep_counter = 0
        for sec in ugc_season.get("sections") or []:
            for ep in sec.get("episodes") or []:
                ep_counter += 1
                ep_bvid = str(ep.get("bvid") or real_bvid)
                ep_cid = int(ep.get("cid") or 0)
                arc = ep.get("arc") or {}
                ep_dur = int(arc.get("duration") or ep.get("page", {}).get("duration") or 0)
                ep_title = str(ep.get("title") or f"第 {ep_counter} 集").strip()
                item_key = f"{ep_bvid}_{ep_cid}"
                if ep_bvid == real_bvid:
                    selected_idx = ep_counter - 1
                episodes.append(
                    OnlineEpisodeItem(
                        index=ep_counter,
                        item_key=item_key,
                        title=ep_title,
                        duration_sec=ep_dur,
                        url=f"https://www.bilibili.com/video/{ep_bvid}",
                        bvid=ep_bvid,
                        cid=ep_cid,
                        page=1,
                        cached=_is_item_archived(item_key),
                    )
                )

    # Single-part video
    if not episodes:
        cid = int(data.get("cid") or (pages[0]["cid"] if pages else 0))
        dur = int(data.get("duration") or (pages[0].get("duration", 0) if pages else 0))
        item_key = f"{real_bvid}_{cid}"
        episodes.append(
            OnlineEpisodeItem(
                index=1,
                item_key=item_key,
                title=main_title,
                duration_sec=dur,
                url=f"https://www.bilibili.com/video/{real_bvid}",
                bvid=real_bvid,
                cid=cid,
                page=1,
                cached=_is_item_archived(item_key),
            )
        )

    if len(episodes) > 1:
        _save_collection_manifest(
            _downloads_root() / _safe_folder_name(collection_title, real_bvid),
            collection_title,
            "bilibili",
            episodes,
        )

    warnings: list[str] = []
    if not settings.bilibili_sessdata.strip():
        warnings.append(
            "提示：当前未配置 B 站 SESSDATA，若视频仅含 B 站 AI 字幕可能无法返回（可在设置中选填 SESSDATA）。"
        )

    return UrlProbeResponse(
        platform="bilibili",
        collection_title=collection_title,
        is_collection=len(episodes) > 1,
        selected_index=selected_idx,
        episodes=episodes,
        expired=False,
        warnings=warnings,
    )


def _extract_youtube_id(url: str) -> str:
    m = _YT_ID_RE.search(url)
    if m:
        return m.group(1)
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    if "v" in qs and qs["v"]:
        return qs["v"][0]
    raise MediaPipelineError("无法从 YouTube 链接中提取视频 ID。", status_code=400)


def probe_youtube_url(url: str) -> UrlProbeResponse:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    playlist_id = qs.get("list", [None])[0]
    ytdlp_bin = settings.binaries().get("yt_dlp")
    yt_proxy = _resolve_youtube_proxy()

    # If URL is a YouTube playlist and yt-dlp is installed, probe playlist items cleanly
    if playlist_id and ytdlp_bin:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        ytdlp_cmd = [ytdlp_bin, "--flat-playlist", "--dump-single-json"]
        if yt_proxy:
            ytdlp_cmd.extend(["--proxy", yt_proxy])
        ytdlp_cmd.append(url)
        proc = subprocess.run(
            ytdlp_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20.0,
            creationflags=creationflags,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                info = json.loads(proc.stdout)
                entries = info.get("entries") or []
                if len(entries) > 1:
                    pl_title = str(info.get("title") or "YouTube 播放列表").strip()
                    target_vid = ""
                    try:
                        target_vid = _extract_youtube_id(url)
                    except MediaPipelineError:
                        pass
                    sel_idx = 0
                    eps: list[OnlineEpisodeItem] = []
                    for i, ent in enumerate(entries):
                        vid = str(ent.get("id") or "")
                        if not vid:
                            continue
                        if vid == target_vid:
                            sel_idx = len(eps)
                        ikey = f"yt_{vid}"
                        eps.append(
                            OnlineEpisodeItem(
                                index=len(eps) + 1,
                                item_key=ikey,
                                title=str(ent.get("title") or vid),
                                duration_sec=int(ent.get("duration") or 0),
                                url=f"https://www.youtube.com/watch?v={vid}",
                                page=len(eps) + 1,
                                cached=_is_item_archived(ikey),
                            )
                        )
                    if eps:
                        if len(eps) > 1:
                            _save_collection_manifest(
                                _downloads_root() / _safe_folder_name(pl_title, "YouTube"),
                                pl_title,
                                "youtube",
                                eps,
                            )
                        return UrlProbeResponse(
                            platform="youtube",
                            collection_title=pl_title,
                            is_collection=len(eps) > 1,
                            selected_index=sel_idx,
                            episodes=eps,
                        )
            except Exception:
                pass

    vid = _extract_youtube_id(url)
    ikey = f"yt_{vid}"
    title = f"YouTube · {vid}"
    try:
        with httpx.Client(timeout=8.0, proxy=yt_proxy, verify=_lenient_ssl_context()) as client:
            r = client.get(
                "https://www.youtube.com/oembed",
                params={"url": f"https://www.youtube.com/watch?v={vid}", "format": "json"},
            )
            if r.status_code == 200:
                title = str(r.json().get("title") or title).strip()
    except Exception:
        pass

    return UrlProbeResponse(
        platform="youtube",
        collection_title=title,
        is_collection=False,
        selected_index=0,
        episodes=[
            OnlineEpisodeItem(
                index=1,
                item_key=ikey,
                title=title,
                duration_sec=0,
                url=f"https://www.youtube.com/watch?v={vid}",
                page=1,
                cached=_is_item_archived(ikey),
            )
        ],
    )


def probe_online_url(url: str) -> UrlProbeResponse:
    valid_url = validate_supported_url(url)
    platform = _detect_platform(valid_url)
    if platform == "bilibili":
        return probe_bilibili_url(valid_url)
    return probe_youtube_url(valid_url)


def resolve_bilibili_playurl(bvid: str, cid: int) -> Optional[str]:
    """Resolve progressive MP4 CDN URL for instant Range proxy streaming & archiving."""
    cache_key = f"{bvid}:{cid}"
    now = time.time()
    cached = _PLAYURL_CACHE.get(cache_key)
    if cached and now - cached[0] < 1800:
        return cached[1]

    try:
        with httpx.Client(timeout=12.0, headers=_bili_headers()) as client:
            resp = client.get(
                "https://api.bilibili.com/x/player/playurl",
                params={
                    "bvid": bvid,
                    "cid": cid,
                    "qn": 64,  # 720P progressive MP4
                    "fnval": 1,
                    "platform": "html5",
                    "high_quality": 1,
                },
            )
            body = resp.json()
            durl = (body.get("data") or {}).get("durl") or []
            if durl and durl[0].get("url"):
                stream_url = str(durl[0]["url"])
                _PLAYURL_CACHE[cache_key] = (now, stream_url)
                return stream_url
    except Exception:
        pass
    return None


def _bcc_body_to_raw_cues(body_items: list[dict[str, Any]]) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    for item in body_items:
        txt = str(item.get("content") or "").strip()
        if not txt:
            continue
        start_ms = max(0, int(round(float(item.get("from", 0.0)) * 1000)))
        end_ms = max(start_ms + 100, int(round(float(item.get("to", start_ms / 1000 + 2.0)) * 1000)))
        out.append((start_ms, end_ms, txt))
    return out


def _pair_foreign_and_zh_tracks(
    primary_track: list[tuple[int, int, str]],
    zh_track: list[tuple[int, int, str]],
) -> list[Cue]:
    cues: list[Cue] = []
    for idx, (s_ms, e_ms, text) in enumerate(primary_track):
        trans = ""
        if zh_track:
            nearest = min(zh_track, key=lambda z: abs(z[0] - s_ms))
            if abs(nearest[0] - s_ms) <= 1000 and nearest[2] != text:
                trans = nearest[2]
        cues.append(
            Cue(
                index=idx,
                start_ms=s_ms,
                end_ms=e_ms,
                text=text,
                translation=trans,
            )
        )
    return cues


def _write_srt_backup(cues: list[Cue], target_srt: Path) -> None:
    def _fmt_srt_ts(ms: int) -> str:
        h = ms // 3600000
        rem = ms % 3600000
        m = rem // 60000
        rem %= 60000
        s = rem // 1000
        millis = rem % 1000
        return f"{h:02d}:{m:02d}:{s:02d},{millis:03d}"

    blocks: list[str] = []
    for i, c in enumerate(cues, start=1):
        lines = [str(i), f"{_fmt_srt_ts(c.start_ms)} --> {_fmt_srt_ts(c.end_ms)}", c.text]
        if c.translation:
            lines.append(c.translation)
        blocks.append("\n".join(lines))
    target_srt.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def _fetch_bilibili_subtitles(
    bvid: str, cid: int, language_hint: Optional[Language]
) -> tuple[list[Cue], Language, list[str]]:
    warnings: list[str] = []
    sub_list: list[dict[str, Any]] = []

    try:
        with httpx.Client(timeout=12.0, headers=_bili_headers()) as client:
            r1 = client.get(
                "https://api.bilibili.com/x/player/v2",
                params={"bvid": bvid, "cid": cid},
            )
            b1 = r1.json()
            sub_list = ((b1.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
            if not sub_list:
                r2 = client.get(
                    "https://api.bilibili.com/x/web-interface/view",
                    params={"bvid": bvid},
                )
                b2 = r2.json()
                sub_list = ((b2.get("data") or {}).get("subtitle") or {}).get("list") or []

            fetched_tracks: dict[str, list[tuple[int, int, str]]] = {}
            for sub in sub_list:
                lan = str(sub.get("lan") or "").strip()
                sub_url = str(sub.get("subtitle_url") or "").strip()
                if not sub_url:
                    continue
                if sub_url.startswith("//"):
                    sub_url = "https:" + sub_url
                sr = client.get(sub_url)
                if sr.status_code == 200:
                    bcc = sr.json()
                    parsed_items = _bcc_body_to_raw_cues(bcc.get("body") or [])
                    if parsed_items:
                        fetched_tracks[lan] = parsed_items
    except Exception as exc:
        warnings.append(f"拉取 B 站字幕接口异常: {exc}")
        fetched_tracks = {}

    if not fetched_tracks:
        msg = "该集暂未获取到 B 站软字幕轨（可能为画面硬字幕，或需在设置中填写 SESSDATA 获取 AI 字幕）。你可手动导入字幕或使用「无字幕识别」。"
        return [], language_hint or "ja", [msg]

    # Pick primary foreign track (ja / ai-ja / en / ai-en) and Chinese translation track
    ja_keys = [k for k in fetched_tracks if "ja" in k.lower() or "jp" in k.lower()]
    en_keys = [k for k in fetched_tracks if "en" in k.lower()]
    zh_keys = [k for k in fetched_tracks if "zh" in k.lower() or "cn" in k.lower()]

    primary_items: list[tuple[int, int, str]] = []
    zh_items: list[tuple[int, int, str]] = fetched_tracks[zh_keys[0]] if zh_keys else []
    detected_lang: Language = language_hint or "ja"

    if language_hint == "en" and en_keys:
        primary_items = fetched_tracks[en_keys[0]]
        detected_lang = "en"
    elif language_hint == "ja" and ja_keys:
        primary_items = fetched_tracks[ja_keys[0]]
        detected_lang = "ja"
    elif ja_keys:
        primary_items = fetched_tracks[ja_keys[0]]
        detected_lang = "ja"
    elif en_keys:
        primary_items = fetched_tracks[en_keys[0]]
        detected_lang = "en"
    else:
        # Only Chinese or single unknown track returned
        first_key = next(iter(fetched_tracks))
        primary_items = fetched_tracks[first_key]
        zh_items = []

    cues = _pair_foreign_and_zh_tracks(primary_items, zh_items)
    if not language_hint and cues:
        detected_lang = detect_language(cues)
    return cues, detected_lang, warnings


def _spawn_bilibili_archive_download(
    bvid: str, cid: int, page: int, out_mp4: Path
) -> None:
    """Background archiver: downloads lightweight MP4 to local disk so episode survives link takedowns."""
    key = str(out_mp4)
    if key in _ACTIVE_BG_DOWNLOADS or out_mp4.exists():
        return
    _ACTIVE_BG_DOWNLOADS.add(key)

    def _worker() -> None:
        part_fp = out_mp4.with_suffix(".mp4.part")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            bins = settings.binaries()

            # Tier 1: BBDown if installed
            if bins.get("bbdown"):
                cmd = [
                    bins["bbdown"],
                    f"https://www.bilibili.com/video/{bvid}",
                    "-p",
                    str(page),
                    "--dfn-priority",
                    "720P 高清,1080P 高清",
                    "--work-dir",
                    str(out_mp4.parent),
                    "-F",
                    out_mp4.stem,
                ]
                sess = settings.bilibili_sessdata.strip()
                if sess:
                    cmd.extend(["-c", sess if "SESSDATA=" in sess else f"SESSDATA={sess}"])
                subprocess.run(cmd, capture_output=True, timeout=600, creationflags=creationflags)
                if out_mp4.exists() and out_mp4.stat().st_size > 1024:
                    return

            # Tier 2: Direct progressive MP4 stream via httpx
            stream_url = resolve_bilibili_playurl(bvid, cid)
            if stream_url:
                with httpx.Client(timeout=120.0, headers=_bili_headers(), follow_redirects=True) as client:
                    with client.stream("GET", stream_url) as resp:
                        if resp.status_code < 400:
                            with part_fp.open("wb") as f:
                                for chunk in resp.iter_bytes(256 * 1024):
                                    if chunk:
                                        f.write(chunk)
                            if part_fp.exists() and part_fp.stat().st_size > 1024:
                                part_fp.replace(out_mp4)
        except Exception:
            try:
                part_fp.unlink(missing_ok=True)
            except OSError:
                pass
        finally:
            _ACTIVE_BG_DOWNLOADS.discard(key)

    threading.Thread(target=_worker, daemon=True).start()


def _parse_yt_timedtext_xml(xml_text: str) -> list[tuple[int, int, str]]:
    out: list[tuple[int, int, str]] = []
    try:
        root = ET.fromstring(xml_text)
        for node in root.findall(".//text"):
            raw = "".join(node.itertext()).strip()
            txt = html.unescape(raw).replace("\n", " ").strip()
            if not txt:
                continue
            start_sec = float(node.attrib.get("start", "0"))
            dur_sec = float(node.attrib.get("dur", "2.0"))
            s_ms = max(0, int(round(start_sec * 1000)))
            e_ms = max(s_ms + 100, int(round((start_sec + dur_sec) * 1000)))
            out.append((s_ms, e_ms, txt))
    except Exception:
        pass
    return out


def _normalize_yt_snippets(raw_items: list[dict[str, Any]]) -> list[tuple[int, int, str]]:
    parsed: list[list[Any]] = []
    for item in raw_items:
        raw_txt = html.unescape(str(item.get("text") or ""))
        txt = " ".join(line.strip() for line in raw_txt.splitlines() if line.strip()).strip()
        if not txt:
            continue
        start_sec = float(item.get("start") or 0.0)
        dur_sec = float(item.get("duration") or 2.0)
        s_ms = max(0, int(round(start_sec * 1000)))
        e_ms = max(s_ms + 120, int(round((start_sec + dur_sec) * 1000)))
        parsed.append([s_ms, e_ms, txt])

    # Clamp overlapping YouTube rolling-window durations cleanly
    for i in range(len(parsed) - 1):
        next_start = parsed[i + 1][0]
        if parsed[i][1] > next_start and next_start > parsed[i][0] + 120:
            parsed[i][1] = next_start

    return [(int(x[0]), int(x[1]), str(x[2])) for x in parsed]


def _fetch_youtube_subtitles(
    video_id: str, item_dir: Path, item_key: str, language_hint: Optional[Language]
) -> tuple[list[Cue], Language, list[str]]:
    warnings: list[str] = []
    ytdlp_bin = settings.binaries().get("yt_dlp")
    yt_proxy = _resolve_youtube_proxy()
    url = f"https://www.youtube.com/watch?v={video_id}"

    # Tier 1: youtube-transcript-api (<1s InnerTube CC extraction, manual CC preferred)
    try:
        import requests
        from requests.adapters import HTTPAdapter
        from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore[import-not-found]
        from youtube_transcript_api.proxies import GenericProxyConfig  # type: ignore[import-not-found]

        class _LenientTLSAdapter(HTTPAdapter):
            def init_poolmanager(self, *args: Any, **kwargs: Any) -> Any:
                kwargs["ssl_context"] = _lenient_ssl_context()
                return super().init_poolmanager(*args, **kwargs)

            def proxy_manager_for(self, *args: Any, **kwargs: Any) -> Any:
                kwargs["ssl_context"] = _lenient_ssl_context()
                return super().proxy_manager_for(*args, **kwargs)

        t_list = []
        last_yt_err: Optional[Exception] = None
        proxy_candidates = [yt_proxy, None] if yt_proxy else [None]
        for cand_proxy in proxy_candidates:
            try:
                sess = requests.Session()
                sess.trust_env = False
                sess.headers.update({"User-Agent": _BILI_HEADERS["User-Agent"]})
                sess.mount("https://", _LenientTLSAdapter())
                proxy_cfg = (
                    GenericProxyConfig(http_url=cand_proxy, https_url=cand_proxy)
                    if cand_proxy
                    else None
                )
                ytt = YouTubeTranscriptApi(proxy_config=proxy_cfg, http_client=sess)
                t_list = list(ytt.list(video_id))
                if t_list:
                    break
            except Exception as inner_exc:
                last_yt_err = inner_exc
                continue

        if not t_list and last_yt_err is not None:
            raise last_yt_err
        if t_list:
            ja_manual = [t for t in t_list if not t.is_generated and t.language_code.lower().startswith("ja")]
            en_manual = [t for t in t_list if not t.is_generated and t.language_code.lower().startswith("en")]
            ja_auto = [t for t in t_list if t.is_generated and t.language_code.lower().startswith("ja")]
            en_auto = [t for t in t_list if t.is_generated and t.language_code.lower().startswith("en")]
            zh_tracks = [t for t in t_list if t.language_code.lower().startswith("zh")]

            chosen_tr = None
            detected_lang: Language = language_hint or "en"
            if language_hint == "ja" and (ja_manual or ja_auto):
                chosen_tr = (ja_manual or ja_auto)[0]
                detected_lang = "ja"
            elif language_hint == "en" and (en_manual or en_auto):
                chosen_tr = (en_manual or en_auto)[0]
                detected_lang = "en"
            elif en_manual or ja_manual:
                if ja_manual and not en_manual:
                    chosen_tr = ja_manual[0]
                    detected_lang = "ja"
                else:
                    chosen_tr = en_manual[0]
                    detected_lang = "en"
            elif en_auto or ja_auto:
                if ja_auto and not en_auto:
                    chosen_tr = ja_auto[0]
                    detected_lang = "ja"
                else:
                    chosen_tr = en_auto[0]
                    detected_lang = "en"
            else:
                chosen_tr = t_list[0]

            if chosen_tr is not None:
                prim_raw = chosen_tr.fetch().to_raw_data()
                prim_items = _normalize_yt_snippets(prim_raw)
                zh_items: list[tuple[int, int, str]] = []
                if zh_tracks and zh_tracks[0].language_code != chosen_tr.language_code:
                    try:
                        zh_items = _normalize_yt_snippets(zh_tracks[0].fetch().to_raw_data())
                    except Exception:
                        zh_items = []
                if prim_items:
                    cues = _pair_foreign_and_zh_tracks(prim_items, zh_items)
                    if not language_hint and cues:
                        detected_lang = detect_language(cues)
                    return cues, detected_lang, warnings
    except ImportError:
        pass
    except Exception as exc:
        warnings.append(f"YouTube CC 快速提取未命中，尝试备用通道: {exc}")

    # Tier 2: yt-dlp subtitle-only extraction (--skip-download)
    if ytdlp_bin:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            ytdlp_sub_cmd = [
                ytdlp_bin,
                "--no-playlist",
                "--skip-download",
                "--legacy-server-connect",
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs",
                "ja.*,en.*,zh.*",
                "--convert-subs",
                "srt",
                "-o",
                str(item_dir / f"{item_key}.%(ext)s"),
            ]
            if yt_proxy:
                ytdlp_sub_cmd.extend(["--proxy", yt_proxy])
            ytdlp_sub_cmd.append(url)
            subprocess.run(
                ytdlp_sub_cmd,
                capture_output=True,
                timeout=35.0,
                creationflags=creationflags,
            )
            subs = sorted(
                p
                for p in item_dir.iterdir()
                if item_key in p.name and p.suffix.lower() in SUBTITLE_EXTENSIONS
            )
            if subs:
                foreign = [
                    p for p in subs if any(tag in p.name.lower() for tag in (".ja", ".en"))
                ]
                chosen = foreign[0] if foreign else subs[0]
                cues, lang = parse_subtitle_file(chosen, language_hint=language_hint)
                if cues:
                    return cues, lang, warnings
        except Exception:
            pass

    # Tier 3: Direct YouTube watch-page captionTracks extraction
    try:
        with httpx.Client(
            timeout=12.0,
            follow_redirects=True,
            proxy=yt_proxy,
            verify=_lenient_ssl_context(),
            headers={"User-Agent": _BILI_HEADERS["User-Agent"], "Accept-Language": "en-US,en;q=0.9"},
        ) as client:
            html_text = client.get(url).text
            m = re.search(r'"captionTracks":\s*(\[.*?\])', html_text)
            if m:
                tracks = json.loads(m.group(1))
                fetched: dict[str, list[tuple[int, int, str]]] = {}
                for tr in tracks:
                    code = str(tr.get("languageCode") or "")
                    base_url = str(tr.get("baseUrl") or "")
                    if not base_url:
                        continue
                    if not any(code.startswith(p) for p in ("ja", "en", "zh")):
                        continue
                    sep = "&" if "?" in base_url else "?"
                    xml_resp = client.get(f"{base_url}{sep}{urlencode({'fmt': 'srv1'})}")
                    if xml_resp.status_code == 200:
                        items = _parse_yt_timedtext_xml(xml_resp.text)
                        if items:
                            fetched[code] = items

                if fetched:
                    ja_k = [k for k in fetched if k.startswith("ja")]
                    en_k = [k for k in fetched if k.startswith("en")]
                    zh_k = [k for k in fetched if k.startswith("zh")]
                    zh_track = fetched[zh_k[0]] if zh_k else []
                    if language_hint == "ja" and ja_k:
                        prim, dlang = fetched[ja_k[0]], "ja"
                    elif en_k:
                        prim, dlang = fetched[en_k[0]], "en"
                    elif ja_k:
                        prim, dlang = fetched[ja_k[0]], "ja"
                    else:
                        prim, dlang = next(iter(fetched.values())), (language_hint or "en")
                        zh_track = []
                    return _pair_foreign_and_zh_tracks(prim, zh_track), dlang, warnings  # type: ignore[return-value]
    except Exception as exc:
        warnings.append(f"提取 YouTube 在线字幕受限: {exc}")

    warnings.append("未能自动拉取该 YouTube 视频字幕（该视频可能未开放 CC 字幕轨），你可手动导入外部字幕。")
    return [], language_hint or "en", warnings


def _download_bilibili_mp4_sync(bvid: str, cid: int, page: int, out_mp4: Path) -> None:
    """Synchronous single-episode archive helper used by both background & sequential batch workers."""
    key = str(out_mp4)
    if key in _ACTIVE_BG_DOWNLOADS or (out_mp4.exists() and out_mp4.stat().st_size > 1024):
        return
    _ACTIVE_BG_DOWNLOADS.add(key)
    part_fp = out_mp4.with_suffix(".mp4.part")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        bins = settings.binaries()
        if bins.get("bbdown"):
            cmd = [
                bins["bbdown"],
                f"https://www.bilibili.com/video/{bvid}",
                "-p",
                str(page),
                "--dfn-priority",
                "720P 高清,1080P 高清",
                "--work-dir",
                str(out_mp4.parent),
                "-F",
                out_mp4.stem,
            ]
            sess = settings.bilibili_sessdata.strip()
            if sess:
                cmd.extend(["-c", sess if "SESSDATA=" in sess else f"SESSDATA={sess}"])
            subprocess.run(cmd, capture_output=True, timeout=600, creationflags=creationflags)
            if out_mp4.exists() and out_mp4.stat().st_size > 1024:
                return

        stream_url = resolve_bilibili_playurl(bvid, cid)
        if stream_url:
            item_key = f"{bvid}_{cid}"
            dir_key = str(out_mp4.parent.resolve())
            with httpx.Client(timeout=120.0, headers=_bili_headers(), follow_redirects=True) as client:
                with client.stream("GET", stream_url) as resp:
                    if resp.status_code < 400:
                        with part_fp.open("wb") as f:
                            for chunk in resp.iter_bytes(256 * 1024):
                                if item_key in _CANCELLED_ITEMS or dir_key in _CANCELLED_DIRS:
                                    raise RuntimeError("Download cancelled by user")
                                if chunk:
                                    f.write(chunk)
                        if (
                            item_key not in _CANCELLED_ITEMS
                            and dir_key not in _CANCELLED_DIRS
                            and part_fp.exists()
                            and part_fp.stat().st_size > 1024
                        ):
                            part_fp.replace(out_mp4)
    except Exception:
        try:
            part_fp.unlink(missing_ok=True)
        except OSError:
            pass
    finally:
        _ACTIVE_BG_DOWNLOADS.discard(key)


def load_online_source(
    req: UrlSourceRequest, *, _sync_archive: bool = False
) -> SessionDetailResponse:
    """
    Load a single Bilibili or YouTube episode:
    - Reuses archived .echo.cache.json + .mp4 immediately if already cached (even if online link expired!)
    - Never marks empty 0-cue caches as cache_hit so retries or external subtitles work cleanly
    - Fetches & pairs subtitles in <1s
    - Starts playback immediately via local Range stream proxy (Bilibili) or YT IFrame / local MP4 (YouTube)
    - Archives lightweight MP4 in background for offline resilience
    """
    valid_url = validate_supported_url(req.url)
    platform = _detect_platform(valid_url)

    if platform == "bilibili":
        if req.bvid and req.cid:
            bvid, cid, page = req.bvid, req.cid, req.page or 1
            ep_title = req.episode_title or bvid
            col_title = req.collection_title or ep_title
        else:
            probe = probe_bilibili_url(valid_url)
            ep = probe.episodes[probe.selected_index]
            bvid = ep.bvid or ""
            cid = ep.cid or 0
            page = ep.page
            ep_title = ep.title
            col_title = probe.collection_title

        item_key = f"{bvid}_{cid}"
        _CANCELLED_ITEMS.discard(item_key)
        series_folder = _safe_folder_name(col_title, bvid)
        ep_prefix = (
            f"P{page:02d}_{_safe_folder_name(ep_title, item_key)}"
            if col_title != ep_title
            else _safe_folder_name(ep_title, item_key)
        )
        item_dir = _downloads_root() / series_folder
        item_dir.mkdir(parents=True, exist_ok=True)
        _CANCELLED_DIRS.discard(str(item_dir.resolve()))

        target_mp4 = item_dir / f"{ep_prefix}_[{item_key}].mp4"
        target_srt = item_dir / f"{ep_prefix}_[{item_key}].srt"
        target_cache = item_dir / f"{ep_prefix}_[{item_key}].echo.cache.json"

        arch_video, arch_sub, arch_cache = _find_archived_item(item_key)
        actual_mp4 = arch_video or target_mp4
        actual_cache = arch_cache or target_cache
        sess_id = f"bili_{item_key}"

        warnings: list[str] = []
        cache_hit = False

        if _cache_has_cues(actual_cache):
            raw_cache = EchoCacheV1.model_validate_json(
                actual_cache.read_text(encoding="utf-8")
            )
            data = raw_cache
            cache_hit = True
        else:
            cues, detected_lang, sub_warns = _fetch_bilibili_subtitles(
                bvid=bvid, cid=cid, language_hint=req.language
            )
            warnings.extend(sub_warns)
            if cues:
                _write_srt_backup(cues, target_srt)
                cues = try_populate_tokens(cues, detected_lang, warnings)
            data = EchoCacheV1(
                schema_version="1.0",
                language=detected_lang,
                source_video=f"bilibili://{bvid}/{cid}",
                source_subtitle=target_srt.name if cues else "",
                subtitle_sha256=compute_subtitle_sha256(cues, detected_lang) if cues else "",
                time_offset_ms=0,
                generated_by="echo-bilibili-v1",
                cues=cues,
            )
            if cues:
                cache_manager.save(data, target_path=actual_cache)

        if not data.source_video.startswith("bilibili://"):
            data.source_video = f"bilibili://{bvid}/{cid}"

        has_local_mp4 = actual_mp4.exists() and actual_mp4.stat().st_size > 1024
        stream_url = None if has_local_mp4 else resolve_bilibili_playurl(bvid, cid)

        if not has_local_mp4 and stream_url:
            if _sync_archive:
                _download_bilibili_mp4_sync(bvid, cid, page, actual_mp4)
                has_local_mp4 = actual_mp4.exists() and actual_mp4.stat().st_size > 1024
            else:
                _spawn_bilibili_archive_download(bvid, cid, page, actual_mp4)
        elif not has_local_mp4 and not stream_url:
            warnings.append("原在线视频流已不可访问，已进入本地无视频纯字幕精读模式。")

        media_url = f"/api/media/{sess_id}" if (has_local_mp4 or stream_url) else None
        display_title = f"{col_title} · {ep_title}" if col_title != ep_title else ep_title

        session_store.upsert(
            SessionRecord(
                session_id=sess_id,
                title=display_title,
                episode=f"P{page}" if col_title != ep_title else "",
                language=data.language,
                source_kind="remote",
                video_path=str(actual_mp4),
                subtitle_path=str(arch_sub or target_srt) if (arch_sub or target_srt.exists()) else None,
                cache_path=str(actual_cache),
                cache_hit=cache_hit,
                enriched=any(bool(c.phrases) for c in data.cues),
                data=data,
                updated_at=utc_now_iso(),
            )
        )

        mf_title, siblings = get_collection_for_session(
            sess_id, str(actual_mp4), str(actual_cache)
        )

        return SessionDetailResponse(
            session_id=sess_id,
            title=display_title,
            episode=f"P{page}" if col_title != ep_title else "",
            media_url=media_url,
            source_kind="remote",
            cache_hit=cache_hit,
            enriched=any(bool(c.phrases) for c in data.cues),
            cache_path=str(actual_cache) if actual_cache.exists() else None,
            warnings=warnings,
            collection_title=mf_title or col_title,
            siblings=siblings,
            data=data,
        )

    # YouTube handling
    vid = _extract_youtube_id(valid_url)
    item_key = f"yt_{vid}"
    col_title = (req.collection_title or "").strip()
    if req.episode_title:
        ep_title = req.episode_title
    else:
        probe_yt = probe_youtube_url(valid_url)
        ep_title = probe_yt.episodes[0].title
        if not col_title and probe_yt.is_collection:
            col_title = probe_yt.collection_title

    yt_folder = _safe_folder_name(col_title, "YouTube") if col_title else "YouTube"
    item_dir = _downloads_root() / yt_folder
    item_dir.mkdir(parents=True, exist_ok=True)

    arch_video, arch_sub, arch_cache = _find_archived_item(item_key)
    actual_cache = arch_cache or (
        item_dir / f"{_safe_folder_name(ep_title, item_key)}_[{item_key}].echo.cache.json"
    )
    target_srt = item_dir / f"{_safe_folder_name(ep_title, item_key)}_[{item_key}].srt"
    sess_id = f"yt_{vid}"

    warnings = []
    cache_hit = False
    if _cache_has_cues(actual_cache):
        data = EchoCacheV1.model_validate_json(actual_cache.read_text(encoding="utf-8"))
        cache_hit = True
    else:
        cues, detected_lang, yt_warns = _fetch_youtube_subtitles(
            video_id=vid, item_dir=item_dir, item_key=item_key, language_hint=req.language
        )
        warnings.extend(yt_warns)
        if cues:
            _write_srt_backup(cues, target_srt)
            cues = try_populate_tokens(cues, detected_lang, warnings)
        data = EchoCacheV1(
            schema_version="1.0",
            language=detected_lang,
            source_video=f"youtube:{vid}",
            source_subtitle=target_srt.name if cues else "",
            subtitle_sha256=compute_subtitle_sha256(cues, detected_lang) if cues else "",
            time_offset_ms=0,
            generated_by="echo-youtube-v1",
            cues=cues,
        )
        if cues:
            cache_manager.save(data, target_path=actual_cache)

    media_url = f"/api/media/{sess_id}" if (arch_video and arch_video.exists()) else f"youtube:{vid}"
    display_title = (
        f"{col_title} · {ep_title}"
        if col_title and col_title != ep_title
        else ep_title
    )

    session_store.upsert(
        SessionRecord(
            session_id=sess_id,
            title=display_title,
            episode=f"P{req.page}" if req.page and col_title and col_title != ep_title else "",
            language=data.language,
            source_kind="remote",
            video_path=str(arch_video) if arch_video else None,
            subtitle_path=str(arch_sub or target_srt) if (arch_sub or target_srt.exists()) else None,
            cache_path=str(actual_cache),
            cache_hit=cache_hit,
            enriched=any(bool(c.phrases) for c in data.cues),
            data=data,
            updated_at=utc_now_iso(),
        )
    )

    mf_title, siblings = get_collection_for_session(
        sess_id, str(arch_video) if arch_video else None, str(actual_cache)
    )

    return SessionDetailResponse(
        session_id=sess_id,
        title=display_title,
        episode=f"P{req.page}" if req.page and col_title and col_title != ep_title else "",
        media_url=media_url,
        source_kind="remote",
        cache_hit=cache_hit,
        enriched=any(bool(c.phrases) for c in data.cues),
        cache_path=str(actual_cache) if actual_cache.exists() else None,
        warnings=warnings,
        collection_title=mf_title or col_title,
        siblings=siblings,
        data=data,
    )


def load_online_batch(req: BatchUrlSourceRequest) -> SessionDetailResponse:
    """
    Batch-import multiple episodes from a Bilibili or YouTube collection:
    - Saves collection.json manifest so all imported episodes appear in TopBar 本剧选集
    - Opens active_index episode immediately (<1s) for instant playback
    - Queues sequential background download & subtitle caching for the remaining episodes
    """
    if not req.episodes:
        raise MediaPipelineError("请至少选择一集要导入的视频。", status_code=400)

    first_url = validate_supported_url(req.episodes[0].url)
    platform = _detect_platform(first_url)
    col_title = (req.collection_title or req.episodes[0].title or "在线合集").strip()

    series_dir = _downloads_root() / _safe_folder_name(col_title, "online_collection")
    _save_collection_manifest(series_dir, col_title, platform, req.episodes)

    active_idx = max(0, min(req.active_index, len(req.episodes) - 1))
    active_ep = req.episodes[active_idx]

    detail = load_online_source(
        UrlSourceRequest(
            url=active_ep.url,
            language=req.language,
            bvid=active_ep.bvid,
            cid=active_ep.cid,
            page=active_ep.page,
            episode_title=active_ep.title,
            collection_title=col_title,
        )
    )

    remaining = [ep for idx, ep in enumerate(req.episodes) if idx != active_idx]
    if remaining:
        dir_key = str(series_dir.resolve())
        _CANCELLED_DIRS.discard(dir_key)

        def _batch_worker() -> None:
            for ep in remaining:
                if dir_key in _CANCELLED_DIRS or ep.item_key in _CANCELLED_ITEMS:
                    break
                try:
                    load_online_source(
                        UrlSourceRequest(
                            url=ep.url,
                            language=req.language,
                            bvid=ep.bvid,
                            cid=ep.cid,
                            page=ep.page,
                            episode_title=ep.title,
                            collection_title=col_title,
                        ),
                        _sync_archive=True,
                    )
                except Exception:
                    continue

        threading.Thread(target=_batch_worker, daemon=True).start()

    mf_title, siblings = get_collection_for_session(
        detail.session_id, None, str(series_dir / "collection.json")
    )
    if siblings:
        detail.siblings = siblings
        detail.collection_title = mf_title or col_title

    return detail


def ensure_remote_media_file(rec: SessionRecord) -> Path:
    """
    Ensure a local audio/video file exists on disk for faster-whisper transcription
    when the active session is a Bilibili or YouTube online source.
    """
    if rec.video_path and Path(rec.video_path).exists() and Path(rec.video_path).stat().st_size > 1024:
        return Path(rec.video_path).resolve()

    src_vid = rec.data.source_video or ""
    if src_vid.startswith("bilibili://"):
        parts = src_vid.removeprefix("bilibili://").split("/")
        bvid = parts[0] if parts else ""
        cid = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        out_mp4 = (
            Path(rec.video_path)
            if rec.video_path
            else (_downloads_root() / bvid / f"{bvid}_{cid}.mp4")
        )
        # Wait briefly if background download is already running, else run sync download
        for _ in range(120):
            if str(out_mp4) not in _ACTIVE_BG_DOWNLOADS:
                break
            if out_mp4.exists() and out_mp4.stat().st_size > 1024:
                return out_mp4.resolve()
            time.sleep(0.5)
        if not (out_mp4.exists() and out_mp4.stat().st_size > 1024):
            _download_bilibili_mp4_sync(bvid, cid, 1, out_mp4)
        if out_mp4.exists() and out_mp4.stat().st_size > 1024:
            return out_mp4.resolve()
        raise MediaPipelineError("无法缓存该 B 站视频音轨，请检查网络连接。", status_code=502)

    if src_vid.startswith("youtube:"):
        vid = src_vid.removeprefix("youtube:").strip()
        ytdlp_bin = settings.binaries().get("yt_dlp")
        if not ytdlp_bin:
            raise MediaPipelineError("转写 YouTube 无字幕视频需要 yt-dlp 支持。", status_code=503)
        yt_dir = (
            Path(rec.cache_path).parent
            if rec.cache_path
            else (_downloads_root() / "YouTube")
        )
        yt_dir.mkdir(parents=True, exist_ok=True)
        existing_audio = [
            p
            for p in yt_dir.glob(f"*yt_{vid}*")
            if p.suffix.lower() in {".m4a", ".mp3", ".webm", ".opus", ".mp4"}
            and p.stat().st_size > 1024
        ]
        if existing_audio:
            return existing_audio[0].resolve()

        yt_proxy = _resolve_youtube_proxy()
        out_tmpl = str(yt_dir / f"audio_[yt_{vid}].%(ext)s")
        cmd = [
            ytdlp_bin,
            "--no-playlist",
            "--legacy-server-connect",
            "-f",
            "bestaudio[ext=m4a]/bestaudio/best",
            "-o",
            out_tmpl,
        ]
        if yt_proxy:
            cmd.extend(["--proxy", yt_proxy])
        cmd.append(f"https://www.youtube.com/watch?v={vid}")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        subprocess.run(cmd, capture_output=True, timeout=180.0, creationflags=creationflags)
        downloaded = [
            p
            for p in yt_dir.glob(f"*yt_{vid}*")
            if p.suffix.lower() in {".m4a", ".mp3", ".webm", ".opus", ".mp4"}
            and p.stat().st_size > 1024
        ]
        if downloaded:
            return downloaded[0].resolve()
        raise MediaPipelineError("无法拉取该 YouTube 视频音轨，请检查网络或代理状态。", status_code=502)

    raise MediaPipelineError("未找到可转写的本地媒体音轨。", status_code=404)


def _is_inside_app_data(path_str: Optional[str | Path]) -> bool:
    """Strict safety guard: returns True ONLY for paths inside backend/.data (downloads, uploads, remux, caches)."""
    if not path_str:
        return False
    try:
        target = Path(path_str).resolve()
        data_root = settings.data_dir.resolve()
        return target != data_root and target.is_relative_to(data_root)
    except Exception:
        return False


def _unlink_managed_file(fp: Optional[str | Path]) -> int:
    if not fp or not _is_inside_app_data(fp):
        return 0
    p = Path(fp)
    freed = 0
    for candidate in (p, p.with_suffix(p.suffix + ".part")):
        if candidate.exists() and candidate.is_file() and _is_inside_app_data(candidate):
            try:
                sz = candidate.stat().st_size
                if candidate.name.lower().endswith(".echo.cache.json"):
                    cache_manager.remove_index_by_path(candidate)
                candidate.unlink(missing_ok=True)
                freed += sz
            except OSError:
                pass
    return freed


def delete_managed_session(
    session_id: str, scope: Literal["single", "collection"] = "single"
) -> DeleteSessionResponse:
    """
    Safely delete a session:
    - Local mediaLibrary episodes (e.g. E:\\剧库): ONLY removes sessions/<id>.json; NEVER touches video, subtitle, or companion .echo.cache.json!
    - Online / uploaded episodes (inside backend/.data): removes session JSON + managed media/subtitle/cache files to free disk space.
    - Never touches study.sqlite (bookmarks, flashcards, notes, word_context_cache, study_events).
    """
    rec = session_store.get(session_id)
    raw_deleted = session_store.delete(session_id)
    if rec is None and raw_deleted is None:
        return DeleteSessionResponse(ok=True, deleted_session_ids=[], freed_bytes=0)

    source_kind = rec.source_kind if rec else str((raw_deleted or {}).get("source_kind", "local"))
    video_path = rec.video_path if rec else (raw_deleted or {}).get("video_path")
    sub_path = rec.subtitle_path if rec else (raw_deleted or {}).get("subtitle_path")
    cache_path = rec.cache_path if rec else (raw_deleted or {}).get("cache_path")

    deleted_ids = [session_id]
    freed_bytes = 0

    if source_kind == "article":
        freed_bytes += _unlink_managed_file(cache_path)
        meta_cand = settings.data_dir / "articles" / f"{session_id}.meta.json"
        freed_bytes += _unlink_managed_file(meta_cand)
        return DeleteSessionResponse(
            ok=True, deleted_session_ids=deleted_ids, freed_bytes=freed_bytes
        )

    # Local external library file -> strictly keep all disk files untouched!
    if source_kind != "remote" and not _is_inside_app_data(video_path):
        return DeleteSessionResponse(
            ok=True, deleted_session_ids=deleted_ids, freed_bytes=0
        )

    item_key = session_id.removeprefix("bili_")
    _CANCELLED_ITEMS.add(item_key)

    # Locate series directory if inside downloads/
    series_dir: Optional[Path] = None
    for candidate in (video_path, cache_path, sub_path):
        if candidate and _is_inside_app_data(candidate):
            parent = Path(candidate).resolve().parent
            if parent.parent == _downloads_root().resolve():
                series_dir = parent
                break

    if scope == "collection" and source_kind == "remote":
        _col_title, siblings = get_collection_for_session(session_id, video_path, cache_path)
        sibling_keys = {ep.item_key for ep in siblings}
        if item_key:
            sibling_keys.add(item_key)
        for sk in sibling_keys:
            _CANCELLED_ITEMS.add(sk)
            for sid_cand in (sk, f"bili_{sk}"):
                if sid_cand != session_id and session_store.delete(sid_cand) is not None:
                    deleted_ids.append(sid_cand)

        if (
            series_dir is not None
            and series_dir.exists()
            and series_dir.name != "YouTube"
            and _is_inside_app_data(series_dir)
        ):
            _CANCELLED_DIRS.add(str(series_dir.resolve()))
            for fp in list(series_dir.rglob("*")):
                if fp.is_file():
                    freed_bytes += _unlink_managed_file(fp)
            shutil.rmtree(series_dir, ignore_errors=True)
            return DeleteSessionResponse(
                ok=True, deleted_session_ids=deleted_ids, freed_bytes=freed_bytes
            )

        # Shared YouTube folder -> delete only files belonging to sibling_keys
        for sk in sibling_keys:
            for fp in list(_downloads_root().rglob(f"*{sk}*")):
                if fp.is_file():
                    freed_bytes += _unlink_managed_file(fp)
        return DeleteSessionResponse(
            ok=True, deleted_session_ids=deleted_ids, freed_bytes=freed_bytes
        )

    # Single-episode managed cleanup
    for p in (video_path, sub_path, cache_path):
        freed_bytes += _unlink_managed_file(p)

    if source_kind == "remote" and item_key:
        for fp in list(_downloads_root().rglob(f"*{item_key}*")):
            if fp.is_file():
                freed_bytes += _unlink_managed_file(fp)

    # If dedicated series folder in downloads/ now has zero media/cache files left, tidy up empty folder
    if (
        series_dir is not None
        and series_dir.exists()
        and series_dir.name != "YouTube"
        and _is_inside_app_data(series_dir)
    ):
        remaining_media = [
            f
            for f in series_dir.iterdir()
            if f.is_file() and f.name != "collection.json"
        ]
        if not remaining_media:
            _CANCELLED_DIRS.add(str(series_dir.resolve()))
            (series_dir / "collection.json").unlink(missing_ok=True)
            try:
                series_dir.rmdir()
            except OSError:
                pass

    return DeleteSessionResponse(
        ok=True, deleted_session_ids=deleted_ids, freed_bytes=freed_bytes
    )
