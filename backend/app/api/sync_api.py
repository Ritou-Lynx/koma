from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter

from app.study.github_sync import github_sync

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
