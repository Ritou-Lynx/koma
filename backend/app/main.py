from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import importlib.util
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.config import settings
from app.schemas import HealthResponse
from app.api import ai, articles, grammar, lookup, media, settings_api, sources, study, sync_api


async def _daily_english_curator_loop() -> None:
    """Quiet background renewal: ensures 1 fresh authentic English reading article per calendar day."""
    await asyncio.sleep(4.0)
    while True:
        try:
            from app.media.article_curator import ensure_today_english_article

            await ensure_today_english_article()
        except Exception:
            pass
        await asyncio.sleep(4 * 3600)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    task = asyncio.create_task(_daily_english_curator_loop())
    sync_thread = None
    try:
        from app.study.github_sync import github_sync

        github_sync.start()
        sync_thread = github_sync
    except Exception:
        pass
    try:
        yield
    finally:
        task.cancel()
        if sync_thread is not None:
            try:
                sync_thread.stop()
            except Exception:
                pass


app = FastAPI(
    title="Echo 视频外语精读工作台 API",
    version="0.1.0",
    description="Subscription-First + 本地零成本底座 + 永久缓存外语视频精读后端",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"],
)


@app.get("/api/health", response_model=HealthResponse, tags=["system"])
async def get_health() -> HealthResponse:
    bins = settings.binaries()
    has_sudachi = importlib.util.find_spec("sudachipy") is not None
    has_whisper = importlib.util.find_spec("faster_whisper") is not None
    has_jmdict_file = (settings.data_dir / "jmdict.sqlite").exists()

    tools = {
        "ffmpeg": bool(bins.get("ffmpeg")),
        "ffprobe": bool(bins.get("ffprobe")),
        "ffsubsync": bool(bins.get("ffsubsync")),
        "yt_dlp": bool(bins.get("yt_dlp")),
        "sudachipy": has_sudachi,
        "faster_whisper": has_whisper,
        "jmdict_builtin": True,
        "jmdict_full_sqlite": has_jmdict_file,
    }

    try:
        from app.ai.router import ai_router

        ai_channels = ai_router.probe_channels()
        active_routes = ai_router.active_routes()
    except Exception:
        ai_channels = {
            "codex": bool(bins.get("codex")),
            "agy": bool(bins.get("agy")),
            "claude": bool(bins.get("claude")),
            "opencode": bool(bins.get("opencode")),
            "openai_compat": bool(settings.openai_api_key),
        }
        active_routes = {
            "batch": settings.batch_provider,
            "ask": settings.ask_provider,
            "fast": settings.fast_provider,
        }

    return HealthResponse(
        status="ok",
        media_root=str(settings.media_root),
        tools=tools,
        ai_channels=ai_channels,
        active_routes=active_routes,
    )


app.include_router(sources.router)
app.include_router(articles.router)
app.include_router(grammar.router)
app.include_router(media.router)
app.include_router(ai.router)
app.include_router(lookup.router)
app.include_router(study.router)
app.include_router(sync_api.router)
app.include_router(sync_api.sync_router)
app.include_router(sync_api.mcp_router)
app.include_router(settings_api.router)


@app.get("/{full_path:path}", include_in_schema=False)
async def serve_spa_frontend(full_path: str) -> FileResponse:
    """Single-port production static hosting for Desktop & iPad Tailscale/LAN PWA."""
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")

    dist_dir: Path = (settings.workspace_root / "frontend" / "dist").resolve()
    index_fp = dist_dir / "index.html"
    if not index_fp.is_file():
        raise HTTPException(
            status_code=404,
            detail="前端静态包尚未构建，请在 frontend 目录执行 npm run build",
        )

    cleaned = full_path.strip("/")
    if cleaned:
        candidate = (dist_dir / cleaned).resolve()
        if candidate.is_relative_to(dist_dir) and candidate.is_file():
            return FileResponse(candidate)

    return FileResponse(index_fp)
