from __future__ import annotations

import asyncio
import threading
from typing import Any, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings
from app.study.github_sync import github_sync

# Backward-compatible GitHub-prefixed aliases. The service is channel-aware, so these
# operate on whichever channel is active (GitHub fallback or the i MCP hub).
router = APIRouter(prefix="/api/sync/github", tags=["sync"])


@router.get("/status")
async def get_github_sync_status() -> dict[str, Any]:
    return github_sync.status()


@router.post("/test")
async def test_github_sync() -> dict[str, Any]:
    """Validate the saved token / repo pair without uploading anything."""
    return await asyncio.to_thread(github_sync.test_connection)


@router.post("/run")
async def run_github_sync() -> dict[str, Any]:
    """Pull other devices' snapshots, merge locally, then push this device's snapshot."""
    await asyncio.to_thread(github_sync.sync_now)
    return github_sync.status()


# Channel-generic endpoints (active channel). The settings page calls these so the same
# buttons work for both GitHub and the MCP hub.
sync_router = APIRouter(prefix="/api/sync", tags=["sync"])


@sync_router.get("/status")
async def get_sync_status() -> dict[str, Any]:
    return {**github_sync.status(), "channel": settings.sync_channel}


@sync_router.post("/test")
async def test_sync() -> dict[str, Any]:
    return await asyncio.to_thread(github_sync.test_connection)


@sync_router.post("/run")
async def run_sync() -> dict[str, Any]:
    await asyncio.to_thread(github_sync.sync_now)
    return {**github_sync.status(), "channel": settings.sync_channel}


# MCP hub pairing (loopback OAuth). Pairing runs on a background thread; poll /pair/status.
mcp_router = APIRouter(prefix="/api/sync/mcp", tags=["sync"])
_pairing_lock = threading.Lock()
_pairing: Optional[Any] = None


class McpPairRequest(BaseModel):
    mcp_url: str = ""


@mcp_router.post("/pair")
async def start_mcp_pairing(req: McpPairRequest) -> dict[str, Any]:
    global _pairing
    from app.study.mcp_sync import DEFAULT_MCP_URL, start_pairing

    url = (req.mcp_url or settings.mcp_sync_url or DEFAULT_MCP_URL).strip()
    with _pairing_lock:
        _pairing = await asyncio.to_thread(start_pairing, url)
        return _pairing.as_dict()


@mcp_router.get("/pair/status")
async def mcp_pairing_status() -> dict[str, Any]:
    with _pairing_lock:
        if _pairing is None:
            return {"status": "idle", "message": "", "authorize_url": ""}
        return _pairing.as_dict()


@mcp_router.post("/unpair")
async def unpair_mcp() -> dict[str, Any]:
    from app.study.mcp_sync import McpTokenStore, token_path_for

    McpTokenStore(token_path_for(settings.data_dir)).clear()
    return {"ok": True, "paired": False}