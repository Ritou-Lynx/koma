from __future__ import annotations

import importlib.util
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Query

from app.ai.router import ai_router
from app.config import WORKSPACE_ROOT, settings
from app.media.pipeline import VIDEO_EXTENSIONS
from app.schemas import (
    AppSettingsPayload,
    AppSettingsResponse,
    TestChannelRequest,
    TestChannelResponse,
)

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _mask_key(key: str) -> str:
    k = key.strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}…{k[-4:]}"


def _mcp_token_store():
    from app.study.mcp_sync import McpTokenStore, token_path_for

    return McpTokenStore(token_path_for(settings.data_dir))


def _is_tailscale_ipv4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return False
    a, b = int(parts[0]), int(parts[1])
    # Tailscale uses CGNAT 100.64.0.0/10 (100.64.x.x - 100.127.x.x)
    return a == 100 and 64 <= b <= 127


def _is_lan_ipv4(ip: str) -> bool:
    parts = ip.split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts):
        return False
    a, b = int(parts[0]), int(parts[1])
    if a == 192 and b == 168:
        return True
    if a == 10:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    return False


def _detect_access_urls() -> tuple[str, str]:
    """Detect Tailscale remote IPv4 (100.64.0.0/10) and primary LAN IPv4 for iPad access."""
    port = settings.port
    ts_ip = ""
    lan_candidates: list[str] = []

    # 1. Try tailscale CLI if installed
    ts_bin = shutil.which("tailscale")
    if not ts_bin and os.name == "nt":
        prog_ts = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
        if prog_ts.exists():
            ts_bin = str(prog_ts)
    if ts_bin:
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            proc = subprocess.run(
                [ts_bin, "ip", "-4"],
                capture_output=True,
                text=True,
                timeout=2.0,
                creationflags=creationflags,
            )
            if proc.returncode == 0:
                first_line = (proc.stdout or "").strip().splitlines()
                if first_line and _is_tailscale_ipv4(first_line[0].strip()):
                    ts_ip = first_line[0].strip()
        except Exception:
            pass

    # 2. Gather local interface IPv4s via hostname & outbound UDP routing hint
    discovered: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("223.5.5.5", 80))
            primary_ip = s.getsockname()[0]
            if primary_ip:
                discovered.append(primary_ip)
    except Exception:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = str(info[4][0])
            if addr and addr not in discovered:
                discovered.append(addr)
    except Exception:
        pass

    if os.name == "nt" and not ts_ip:
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc_ip = subprocess.run(
                ["ipconfig"],
                capture_output=True,
                text=True,
                encoding="gbk",
                errors="ignore",
                timeout=2.0,
                creationflags=creationflags,
            )
            for m in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", proc_ip.stdout or ""):
                if m not in discovered:
                    discovered.append(m)
        except Exception:
            pass

    for ip in discovered:
        if not ts_ip and _is_tailscale_ipv4(ip):
            ts_ip = ip
        elif _is_lan_ipv4(ip):
            lan_candidates.append(ip)

    # Prefer 192.168.x.x Wi-Fi LAN addresses over virtual WSL/Docker 172.x adapters
    lan_candidates.sort(key=lambda x: (0 if x.startswith("192.168.") else 1, x))
    lan_ip = lan_candidates[0] if lan_candidates else ""

    ts_url = f"http://{ts_ip}:{port}" if ts_ip else ""
    lan_url = f"http://{lan_ip}:{port}" if lan_ip else ""
    return ts_url, lan_url


def _build_settings_response() -> AppSettingsResponse:
    bins = settings.binaries()
    has_sudachi = importlib.util.find_spec("sudachipy") is not None
    has_whisper = importlib.util.find_spec("faster_whisper") is not None
    ts_url, lan_url = _detect_access_urls()

    tools = {
        "ffmpeg": bool(bins.get("ffmpeg")),
        "ffprobe": bool(bins.get("ffprobe")),
        "ffsubsync": bool(bins.get("ffsubsync")),
        "yt_dlp": bool(bins.get("yt_dlp")),
        "bbdown": bool(bins.get("bbdown")),
        "sudachipy": has_sudachi,
        "faster_whisper": has_whisper,
    }

    return AppSettingsResponse(
        media_root=os.getenv("ECHO_MEDIA_ROOT", str(settings.media_root)),
        batch_provider=settings.batch_provider,
        ask_provider=settings.ask_provider,
        fast_provider=settings.fast_provider,
        fallback_chain=",".join(settings.fallback_chain),
        openai_base_url=settings.openai_base_url,
        openai_api_key_set=bool(settings.openai_api_key.strip()),
        openai_api_key_masked=_mask_key(settings.openai_api_key),
        openai_fast_model=settings.openai_fast_model,
        openai_ask_model=settings.openai_ask_model,
        openai_batch_model=settings.openai_batch_model,
        openai_search_model=os.getenv("OPENAI_SEARCH_MODEL", "").strip(),
        openai_search_model_effective=settings.openai_search_model,
        ffmpeg_bin=os.getenv("FFMPEG_BIN", ""),
        ffprobe_bin=os.getenv("FFPROBE_BIN", ""),
        ffsubsync_bin=os.getenv("FFSUBSYNC_BIN", ""),
        ytdlp_bin=os.getenv("YTDLP_BIN", ""),
        bbdown_bin=os.getenv("BBDOWN_BIN", ""),
        imcp_url=settings.imcp_url,
        grammar_dir=os.getenv("ECHO_GRAMMAR_DIR", str(settings.grammar_dir)),
        feishu_study_dir=settings.feishu_study_dir,
        feishu_inbox_detected=settings.resolved_feishu_inbox_dir() is not None,
        bilibili_sessdata_set=bool(settings.bilibili_sessdata.strip()),
        bilibili_sessdata_masked=_mask_key(settings.bilibili_sessdata),
        gh_sync_enabled=bool(settings.gh_sync_enabled),
        gh_sync_repo=settings.gh_sync_repo,
        gh_sync_token_set=bool(settings.gh_sync_token.strip()),
        gh_sync_token_masked=_mask_key(settings.gh_sync_token),
        gh_sync_device_name=settings.gh_sync_device_name,
        sync_channel=(getattr(settings, "sync_channel", "github") or "github"),
        mcp_sync_enabled=bool(settings.mcp_sync_enabled),
        mcp_sync_url=settings.mcp_sync_url,
        mcp_sync_device_name=settings.mcp_sync_device_name,
        mcp_sync_paired=_mcp_token_store().is_paired,
        mcp_sync_token_masked=_mcp_token_store().masked(),
        tailscale_url=ts_url,
        lan_url=lan_url,
        tools=tools,
        ai_channels=ai_router.probe_channels(),
        active_routes=ai_router.active_routes(),
    )


def _write_env_updates(updates: dict[str, str]) -> Path:
    env_path = WORKSPACE_ROOT / ".env"
    existing_lines: list[str] = []
    if env_path.exists():
        existing_lines = env_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: list[str] = []

    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            val = remaining.pop(key)
            new_lines.append(f"{key}={val}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}={val}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    for key, val in updates.items():
        os.environ[key] = val
    return env_path


_INSPECT_MAX_FILES = 40000
_COMPANION_CACHE_SUFFIX = ".echo.cache.json"


def _resolve_user_dir(raw: str) -> Path:
    """Resolve a user-typed directory (supports ~, %VAR%, and workspace-relative paths)."""
    text = (raw or "").strip().strip('"').strip("'")
    expanded = os.path.expandvars(os.path.expanduser(text))
    candidate = Path(expanded)
    if not candidate.is_absolute():
        candidate = WORKSPACE_ROOT / expanded
    try:
        return candidate.resolve()
    except OSError:
        return candidate


def _inspect_media_root(raw: str) -> dict[str, object]:
    """Report whether a candidate library root is usable, plus video / cache counts."""
    text = (raw or "").strip()
    if not text:
        return {
            "path": "",
            "resolved": "",
            "exists": False,
            "is_dir": False,
            "video_count": 0,
            "cache_count": 0,
            "series": [],
            "truncated": False,
            "error": "请填写剧库目录路径",
        }

    resolved = _resolve_user_dir(text)
    exists = resolved.exists()
    is_dir = exists and resolved.is_dir()
    video_count = 0
    cache_count = 0
    series: list[str] = []
    truncated = False
    error = ""

    if not exists:
        error = "目录不存在（请检查盘符与拼写）"
    elif not is_dir:
        error = "这是一个文件，请填写文件夹路径"
    else:
        scanned = 0
        try:
            for dirpath, dirnames, filenames in os.walk(resolved):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fname in filenames:
                    scanned += 1
                    if scanned > _INSPECT_MAX_FILES:
                        truncated = True
                        break
                    lower = fname.lower()
                    if lower.endswith(_COMPANION_CACHE_SUFFIX):
                        cache_count += 1
                    elif Path(fname).suffix.lower() in VIDEO_EXTENSIONS:
                        video_count += 1
                        rel_parts = Path(dirpath, fname).relative_to(resolved).parts
                        if len(rel_parts) > 1 and rel_parts[0] not in series and len(series) < 8:
                            series.append(rel_parts[0])
                if truncated:
                    break
        except OSError as exc:
            error = f"读取目录失败：{exc}"

    return {
        "path": text,
        "resolved": str(resolved),
        "exists": exists,
        "is_dir": is_dir,
        "video_count": video_count,
        "cache_count": cache_count,
        "series": series,
        "truncated": truncated,
        "error": error,
    }


def _list_dirs(raw: str) -> dict[str, object]:
    """List sub-directories (or drives when path is empty) for the in-app folder picker."""
    text = (raw or "").strip()
    if not text:
        roots: list[dict[str, str]] = []
        if os.name == "nt":
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                drive_root = Path(f"{letter}:\\")
                try:
                    if drive_root.exists():
                        roots.append({"name": f"{letter}:", "path": f"{letter}:\\"})
                except OSError:
                    continue
        else:
            roots.append({"name": "/", "path": "/"})
        return {
            "path": "",
            "parent": None,
            "dirs": roots,
            "is_root": True,
            "error": "",
        }

    resolved = _resolve_user_dir(text)
    if not resolved.exists():
        return {
            "path": str(resolved),
            "parent": None,
            "dirs": [],
            "is_root": False,
            "error": "目录不存在",
        }
    if not resolved.is_dir():
        return {
            "path": str(resolved),
            "parent": None,
            "dirs": [],
            "is_root": False,
            "error": "这不是文件夹",
        }

    dirs: list[dict[str, str]] = []
    try:
        for entry in sorted(resolved.iterdir(), key=lambda p: p.name.lower()):
            try:
                if entry.name.startswith(".") or not entry.is_dir():
                    continue
            except OSError:
                continue
            dirs.append({"name": entry.name, "path": str(entry)})
            if len(dirs) >= 500:
                break
    except OSError as exc:
        return {
            "path": str(resolved),
            "parent": None,
            "dirs": [],
            "is_root": False,
            "error": f"读取目录失败：{exc}",
        }

    parent = str(resolved.parent) if resolved.parent != resolved else None
    return {
        "path": str(resolved),
        "parent": parent,
        "dirs": dirs,
        "is_root": False,
        "error": "",
    }


@router.get("", response_model=AppSettingsResponse)
async def get_settings() -> AppSettingsResponse:
    return _build_settings_response()


@router.get("/media-root/inspect")
async def inspect_media_root(path: str = Query(default="")) -> dict[str, object]:
    """Validate a candidate library root before the user saves it."""
    return _inspect_media_root(path)


@router.get("/browse")
async def browse_directories(path: str = Query(default="")) -> dict[str, object]:
    """Directory listing used by the in-app folder picker."""
    return _list_dirs(path)


@router.put("", response_model=AppSettingsResponse)
async def update_settings(payload: AppSettingsPayload) -> AppSettingsResponse:
    updates: dict[str, str] = {
        "ECHO_MEDIA_ROOT": payload.media_root.strip() or "./media",
        "ECHO_BATCH_PROVIDER": payload.batch_provider.strip() or "codex",
        "ECHO_ASK_PROVIDER": payload.ask_provider.strip() or "codex",
        "ECHO_FAST_PROVIDER": payload.fast_provider.strip() or "openai_compat",
        "ECHO_FALLBACK_CHAIN": payload.fallback_chain.strip()
        or "codex,agy,claude,opencode,openai_compat",
        "OPENAI_BASE_URL": payload.openai_base_url.strip()
        or "https://api.minimax.chat/v1",
        "OPENAI_FAST_MODEL": payload.openai_fast_model.strip() or "MiniMax-Text-01",
        "OPENAI_ASK_MODEL": payload.openai_ask_model.strip() or "MiniMax-Text-01",
        "OPENAI_BATCH_MODEL": payload.openai_batch_model.strip() or "MiniMax-Text-01",
        "OPENAI_SEARCH_MODEL": payload.openai_search_model.strip(),
        "FFMPEG_BIN": payload.ffmpeg_bin.strip(),
        "FFPROBE_BIN": payload.ffprobe_bin.strip(),
        "FFSUBSYNC_BIN": payload.ffsubsync_bin.strip(),
        "YTDLP_BIN": payload.ytdlp_bin.strip(),
        "BBDOWN_BIN": payload.bbdown_bin.strip(),
        "ECHO_IMCP_URL": payload.imcp_url.strip(),
        "ECHO_GRAMMAR_DIR": payload.grammar_dir.strip(),
        "ECHO_FEISHU_STUDY_DIR": payload.feishu_study_dir.strip(),
        "ECHO_GH_SYNC_ENABLED": "1" if payload.gh_sync_enabled else "0",
        "ECHO_GH_SYNC_REPO": payload.gh_sync_repo.strip(),
        "ECHO_GH_SYNC_DEVICE_NAME": payload.gh_sync_device_name.strip(),
        "ECHO_SYNC_CHANNEL": payload.sync_channel.strip().lower() or "github",
        "ECHO_MCP_SYNC_ENABLED": "1" if payload.mcp_sync_enabled else "0",
        "ECHO_MCP_SYNC_URL": payload.mcp_sync_url.strip(),
        "ECHO_MCP_SYNC_DEVICE_NAME": payload.mcp_sync_device_name.strip(),
    }
    # Only overwrite secrets if caller explicitly passed a non-None value
    if payload.openai_api_key is not None:
        updates["OPENAI_API_KEY"] = payload.openai_api_key.strip()
    if payload.bilibili_sessdata is not None:
        updates["BILIBILI_SESSDATA"] = payload.bilibili_sessdata.strip()
    if payload.gh_sync_token is not None:
        updates["ECHO_GH_SYNC_TOKEN"] = payload.gh_sync_token.strip()

    _write_env_updates(updates)
    settings.reload()
    try:
        from app.study.github_sync import github_sync

        github_sync.notify_change()
    except Exception:
        pass
    return _build_settings_response()


@router.post("/test-ai", response_model=TestChannelResponse)
async def test_ai_channel(req: TestChannelRequest) -> TestChannelResponse:
    t0 = time.perf_counter()
    target = (req.provider or "").strip() or ai_router.active_routes().get("ask", "codex")
    ok, used_provider, msg = await ai_router.test_provider(target)
    elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
    return TestChannelResponse(
        ok=ok,
        provider=used_provider,
        latency_ms=elapsed_ms,
        message=msg,
    )


_CLI_LOGIN_HINTS: dict[str, str] = {
    "codex": "codex login",
    "claude": "claude",
    "agy": "agy auth login",
    "opencode": "opencode auth login",
}


@router.post("/open-cli-terminal")
async def open_cli_terminal(req: TestChannelRequest) -> dict[str, str | bool]:
    provider = (req.provider or "codex").strip()
    cmd = _CLI_LOGIN_HINTS.get(provider, provider)
    if os.name == "nt":
        try:
            subprocess.Popen(
                [
                    "cmd.exe",
                    "/c",
                    "start",
                    "powershell.exe",
                    "-NoExit",
                    "-Command",
                    f"Write-Host '请在终端执行登录命令： {cmd}' -ForegroundColor Cyan",
                ]
            )
            return {"ok": True, "command": cmd}
        except Exception:
            pass
    return {"ok": False, "command": cmd}
