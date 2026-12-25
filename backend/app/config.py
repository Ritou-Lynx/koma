from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args, **_kwargs):  # type: ignore[misc]
        return False


BACKEND_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = BACKEND_ROOT.parent

# Load .env from workspace root or backend root if present
load_dotenv(WORKSPACE_ROOT / ".env", override=False)
load_dotenv(BACKEND_ROOT / ".env", override=False)


def _ensure_bundled_ffmpeg() -> Optional[str]:
    """Expose imageio-ffmpeg's bundled binary as standard ffmpeg(.exe) on PATH if system ffmpeg is absent."""
    sys_ff = shutil.which("ffmpeg")
    if sys_ff:
        return sys_ff
    try:
        import imageio_ffmpeg  # type: ignore[import-not-found]

        src = Path(imageio_ffmpeg.get_ffmpeg_exe())
        if src.exists():
            bin_dir = BACKEND_ROOT / ".data" / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
            dst = bin_dir / exe_name
            if not dst.exists() or dst.stat().st_size != src.stat().st_size:
                try:
                    os.link(src, dst)
                except OSError:
                    shutil.copy2(src, dst)
            bin_str = str(bin_dir.resolve())
            cur_path = os.environ.get("PATH", "")
            if bin_str not in cur_path.split(os.pathsep):
                os.environ["PATH"] = f"{bin_str}{os.pathsep}{cur_path}"
            return str(dst.resolve())
    except Exception:
        pass
    return None


def _runtime_script_dirs() -> list[Path]:
    """Script directories of the interpreter running this app (dev venv or bundled runtime)."""
    exe_dir = Path(sys.executable).resolve().parent
    candidates = [
        exe_dir / "Scripts",
        exe_dir,
        WORKSPACE_ROOT / "runtime" / "python" / "Scripts",
    ]
    unique: list[Path] = []
    for path in candidates:
        if path not in unique:
            unique.append(path)
    return unique


def resolve_bin(env_key: str, default_name: str) -> Optional[str]:
    """Resolve an executable path via .env override, backend .venv, bundled runtime, bundled bin, or system PATH."""
    override = os.getenv(env_key, "").strip()
    if override:
        expanded = os.path.expandvars(os.path.expanduser(override))
        if Path(expanded).exists():
            return str(Path(expanded).resolve())
        found_override = shutil.which(expanded)
        if found_override:
            return found_override

    for venv_sub in ("Scripts", "bin"):
        for suffix in (".exe", ""):
            candidate = BACKEND_ROOT / ".venv" / venv_sub / f"{default_name}{suffix}"
            if candidate.exists() and candidate.is_file():
                return str(candidate.resolve())

    for script_dir in _runtime_script_dirs():
        for suffix in (".exe", ""):
            candidate = script_dir / f"{default_name}{suffix}"
            if candidate.exists() and candidate.is_file():
                return str(candidate.resolve())

    if default_name == "ffmpeg":
        bundled = _ensure_bundled_ffmpeg()
        if bundled:
            return bundled

    return shutil.which(default_name)


@dataclass
class Settings:
    host: str = field(default_factory=lambda: os.getenv("ECHO_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("ECHO_PORT", "8000")))
    workspace_root: Path = WORKSPACE_ROOT
    backend_root: Path = BACKEND_ROOT
    data_dir: Path = field(default_factory=lambda: BACKEND_ROOT / ".data")
    media_root: Path = field(
        default_factory=lambda: (
            Path(os.getenv("ECHO_MEDIA_ROOT", "./media"))
            if Path(os.getenv("ECHO_MEDIA_ROOT", "./media")).is_absolute()
            else (WORKSPACE_ROOT / os.getenv("ECHO_MEDIA_ROOT", "./media")).resolve()
        )
    )

    batch_provider: str = field(
        default_factory=lambda: os.getenv("ECHO_BATCH_PROVIDER", "codex").strip()
    )
    ask_provider: str = field(
        default_factory=lambda: os.getenv("ECHO_ASK_PROVIDER", "agy").strip()
    )
    fast_provider: str = field(
        default_factory=lambda: os.getenv("ECHO_FAST_PROVIDER", "openai_compat").strip()
    )
    fallback_chain: list[str] = field(
        default_factory=lambda: [
            item.strip()
            for item in os.getenv(
                "ECHO_FALLBACK_CHAIN", "codex,agy,claude,opencode,openai_compat"
            ).split(",")
            if item.strip()
        ]
    )

    openai_base_url: str = field(
        default_factory=lambda: os.getenv(
            "OPENAI_BASE_URL", "https://api.minimax.chat/v1"
        ).rstrip("/")
    )
    openai_api_key: str = field(
        default_factory=lambda: os.getenv("OPENAI_API_KEY", "").strip()
    )
    openai_fast_model: str = field(
        default_factory=lambda: os.getenv("OPENAI_FAST_MODEL", "MiniMax-Text-01").strip()
    )
    openai_ask_model: str = field(
        default_factory=lambda: os.getenv("OPENAI_ASK_MODEL", "MiniMax-Text-01").strip()
    )
    openai_batch_model: str = field(
        default_factory=lambda: os.getenv("OPENAI_BATCH_MODEL", "MiniMax-Text-01").strip()
    )
    # Web search (server-side web_search tool) model used by the AI ask panel when a
    # question needs external facts. Reuses the same OpenAI-compatible base URL and API
    # key as the ask panel; defaults to the ask model. Set OPENAI_SEARCH_MODEL only to
    # override it with another model that supports the server-side web_search tool.
    openai_search_model: str = field(
        default_factory=lambda: (
            os.getenv("OPENAI_SEARCH_MODEL", "").strip()
            or os.getenv("OPENAI_ASK_MODEL", "MiniMax-M3.1-Flash").strip()
        )
    )
    web_search_enabled: bool = field(
        default_factory=lambda: os.getenv("ECHO_WEB_SEARCH_ENABLED", "1").strip().lower()
        in ("1", "true", "yes", "on")
    )
    web_search_timeout: float = field(
        default_factory=lambda: float(
            os.getenv("ECHO_WEB_SEARCH_TIMEOUT", "90").strip() or 90
        )
    )
    custom_cli_cmd: str = field(
        default_factory=lambda: os.getenv("ECHO_CUSTOM_CLI_CMD", "").strip()
    )
    imcp_url: str = field(
        default_factory=lambda: os.getenv("ECHO_IMCP_URL", "").strip()
    )
    gh_sync_enabled: bool = field(
        default_factory=lambda: os.getenv("ECHO_GH_SYNC_ENABLED", "0").strip().lower()
        in ("1", "true", "yes", "on")
    )
    gh_sync_repo: str = field(
        default_factory=lambda: os.getenv("ECHO_GH_SYNC_REPO", "").strip()
    )
    gh_sync_token: str = field(
        default_factory=lambda: os.getenv("ECHO_GH_SYNC_TOKEN", "").strip()
    )
    gh_sync_device_name: str = field(
        default_factory=lambda: os.getenv("ECHO_GH_SYNC_DEVICE_NAME", "").strip()
    )
    # Sync channel: "github" (private repo fallback) or "mcp" (always-on i MCP hub).
    sync_channel: str = field(
        default_factory=lambda: os.getenv("ECHO_SYNC_CHANNEL", "github").strip().lower()
    )
    mcp_sync_enabled: bool = field(
        default_factory=lambda: os.getenv("ECHO_MCP_SYNC_ENABLED", "0").strip().lower()
        in ("1", "true", "yes", "on")
    )
    mcp_sync_url: str = field(
        default_factory=lambda: os.getenv(
            "ECHO_MCP_SYNC_URL", "https://i.ilynx.date/mcp"
        ).strip()
    )
    mcp_sync_device_name: str = field(
        default_factory=lambda: os.getenv("ECHO_MCP_SYNC_DEVICE_NAME", "").strip()
    )
    grammar_dir: Path = field(
        default_factory=lambda: (
            Path(os.path.expandvars(os.path.expanduser(os.getenv("ECHO_GRAMMAR_DIR", "").strip())))
            if os.getenv("ECHO_GRAMMAR_DIR", "").strip()
            and Path(os.path.expandvars(os.path.expanduser(os.getenv("ECHO_GRAMMAR_DIR", "").strip()))).is_absolute()
            else (
                (WORKSPACE_ROOT / os.getenv("ECHO_GRAMMAR_DIR", "").strip()).resolve()
                if os.getenv("ECHO_GRAMMAR_DIR", "").strip()
                else (BACKEND_ROOT / ".data" / "grammar")
            )
        )
    )
    feishu_study_dir: str = field(
        default_factory=lambda: os.getenv("ECHO_FEISHU_STUDY_DIR", "").strip()
    )
    bilibili_sessdata: str = field(
        default_factory=lambda: os.getenv("BILIBILI_SESSDATA", "").strip()
    )
    whisper_model: str = field(
        default_factory=lambda: os.getenv("WHISPER_MODEL", "small").strip()
    )
    whisper_device: str = field(
        default_factory=lambda: os.getenv("WHISPER_DEVICE", "auto").strip()
    )

    def reload(self) -> None:
        """Hot-reload configuration from .env into the singleton in-place."""
        load_dotenv(WORKSPACE_ROOT / ".env", override=True)
        load_dotenv(BACKEND_ROOT / ".env", override=False)
        fresh = Settings()
        for k, v in fresh.__dict__.items():
            setattr(self, k, v)
        self.ensure_dirs()

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "remux").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "downloads").mkdir(parents=True, exist_ok=True)
        (self.data_dir / "articles").mkdir(parents=True, exist_ok=True)
        try:
            self.grammar_dir.mkdir(parents=True, exist_ok=True)
            self._seed_grammar_if_needed()
        except OSError:
            pass
        try:
            self.media_root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def _seed_grammar_if_needed(self) -> None:
        """Populate an empty grammar library with bundled seed data (installed release / dev repo)."""
        if (self.grammar_dir / "index.json").is_file():
            return
        for seed_dir in (
            WORKSPACE_ROOT / "seed" / "grammar",
            WORKSPACE_ROOT / "packaging" / "seed" / "grammar",
        ):
            if (seed_dir / "index.json").is_file():
                shutil.copytree(seed_dir, self.grammar_dir, dirs_exist_ok=True)
                return

    def resolved_feishu_inbox_dir(self) -> Optional[Path]:
        raw = self.feishu_study_dir.strip()
        cand = (
            Path(os.path.expandvars(os.path.expanduser(raw)))
            if raw
            else (Path.home() / "feishu-study")
        )
        try:
            inbox = cand / "inbox"
            if inbox.exists() and inbox.is_dir():
                return inbox.resolve()
        except OSError:
            pass
        return None

    def binaries(self) -> dict[str, Optional[str]]:
        return {
            "ffmpeg": resolve_bin("FFMPEG_BIN", "ffmpeg"),
            "ffprobe": resolve_bin("FFPROBE_BIN", "ffprobe"),
            "ffsubsync": resolve_bin("FFSUBSYNC_BIN", "ffsubsync"),
            "yt_dlp": resolve_bin("YTDLP_BIN", "yt-dlp"),
            "bbdown": resolve_bin("BBDOWN_BIN", "BBDown") or resolve_bin("BBDOWN_BIN", "bbdown"),
            "agy": resolve_bin("AGY_BIN", "agy"),
            "codex": resolve_bin("CODEX_BIN", "codex"),
            "claude": resolve_bin("CLAUDE_BIN", "claude"),
            "opencode": resolve_bin("OPENCODE_BIN", "opencode"),
        }


settings = Settings()
settings.ensure_dirs()
