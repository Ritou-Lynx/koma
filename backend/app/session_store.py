from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.config import settings
from app.schemas import EchoCacheV1, Language, SessionSummary, SourceKind


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_ephemeral_test_path(p: Optional[str]) -> bool:
    if not p:
        return False
    low = p.lower()
    return "pytest-of-" in low or "\\temp\\pytest-" in low or "/tmp/pytest-" in low


def _session_backing_exists(
    video_path: Optional[str],
    subtitle_path: Optional[str],
    cache_path: Optional[str],
) -> bool:
    # Reject leftover pytest temporary paths immediately
    if any(_is_ephemeral_test_path(p) for p in (video_path, subtitle_path, cache_path)):
        return False
    candidates = [p for p in (video_path, subtitle_path, cache_path) if p]
    if not candidates:
        return True
    # Keep session as long as ANY backing artifact (.mp4, subtitle, or .echo.cache.json) exists on disk
    for candidate in candidates:
        try:
            if Path(candidate).exists():
                return True
        except OSError:
            # External drive temporarily disconnected — don't delete user's real history
            return True
    return False


@dataclass
class SessionRecord:
    session_id: str
    title: str
    episode: str
    language: Language
    source_kind: SourceKind
    video_path: Optional[str]
    subtitle_path: Optional[str]
    cache_path: Optional[str]
    cache_hit: bool
    enriched: bool
    data: EchoCacheV1
    updated_at: str = ""

    def to_summary(self) -> SessionSummary:
        duration_ms = self.data.cues[-1].end_ms if self.data.cues else 0
        return SessionSummary(
            session_id=self.session_id,
            title=self.title,
            episode=self.episode,
            language=self.language,
            source_kind=self.source_kind,
            video_path=self.video_path,
            subtitle_path=self.subtitle_path,
            cache_path=self.cache_path,
            cache_hit=self.cache_hit,
            enriched=self.enriched,
            cue_count=len(self.data.cues),
            duration_ms=duration_ms,
            updated_at=self.updated_at or utc_now_iso(),
        )


class SessionStore:
    """Persistent local session registry shared by media and AI pipelines."""

    def __init__(self, root_dir: Optional[Path] = None) -> None:
        self._custom_root_dir = root_dir
        self._mem: dict[str, SessionRecord] = {}

    @property
    def sessions_dir(self) -> Path:
        base = (self._custom_root_dir or settings.data_dir) / "sessions"
        base.mkdir(parents=True, exist_ok=True)
        return base

    def _file_for(self, session_id: str) -> Path:
        safe_id = "".join(c for c in session_id if c.isalnum() or c in "-_")
        return self.sessions_dir / f"{safe_id}.json"

    def upsert(self, record: SessionRecord) -> SessionRecord:
        if not record.updated_at:
            record.updated_at = utc_now_iso()
        self._mem[record.session_id] = record
        # Never pollute real user sessions_dir with pytest ephemeral temp paths
        if self._custom_root_dir is None and any(
            _is_ephemeral_test_path(p)
            for p in (record.video_path, record.subtitle_path, record.cache_path)
        ):
            return record
        payload = {
            "session_id": record.session_id,
            "title": record.title,
            "episode": record.episode,
            "language": record.language,
            "source_kind": record.source_kind,
            "video_path": record.video_path,
            "subtitle_path": record.subtitle_path,
            "cache_path": record.cache_path,
            "cache_hit": record.cache_hit,
            "enriched": record.enriched,
            "updated_at": record.updated_at,
            "data": record.data.model_dump(),
        }
        self._file_for(record.session_id).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return record

    def get(self, session_id: str) -> Optional[SessionRecord]:
        if session_id in self._mem and (
            self._custom_root_dir is not None
            or any(
                _is_ephemeral_test_path(p)
                for p in (
                    self._mem[session_id].video_path,
                    self._mem[session_id].subtitle_path,
                    self._mem[session_id].cache_path,
                )
            )
        ):
            return self._mem[session_id]
        fp = self._file_for(session_id)
        if not fp.exists():
            self._mem.pop(session_id, None)
            return None
        if session_id in self._mem and self._custom_root_dir is not None:
            return self._mem[session_id]
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            video_path = raw.get("video_path")
            subtitle_path = raw.get("subtitle_path")
            cache_path = raw.get("cache_path")
            if not _session_backing_exists(video_path, subtitle_path, cache_path):
                fp.unlink(missing_ok=True)
                self._mem.pop(session_id, None)
                return None

            rec = SessionRecord(
                session_id=raw["session_id"],
                title=raw.get("title", "未命名剧集"),
                episode=raw.get("episode", ""),
                language=raw.get("language", "ja"),
                source_kind=raw.get("source_kind", "local"),
                video_path=video_path,
                subtitle_path=subtitle_path,
                cache_path=cache_path,
                cache_hit=bool(raw.get("cache_hit", False)),
                enriched=bool(raw.get("enriched", False)),
                updated_at=raw.get("updated_at", ""),
                data=EchoCacheV1.model_validate(raw["data"]),
            )
            self._mem[session_id] = rec
            return rec
        except Exception:
            return None

    def update_data(
        self,
        session_id: str,
        data: EchoCacheV1,
        *,
        enriched: Optional[bool] = None,
        cache_path: Optional[str] = None,
    ) -> Optional[SessionRecord]:
        rec = self.get(session_id)
        if not rec:
            return None
        rec.data = data
        if enriched is not None:
            rec.enriched = enriched
        if cache_path is not None:
            rec.cache_path = cache_path
        rec.updated_at = utc_now_iso()
        return self.upsert(rec)

    def list_recent(self, limit: int = 20) -> list[SessionSummary]:
        records: list[SessionRecord] = []
        for fp in list(self.sessions_dir.glob("*.json")):
            rec = self.get(fp.stem)
            if rec:
                records.append(rec)
        records.sort(key=lambda r: r.updated_at, reverse=True)
        return [r.to_summary() for r in records[:limit]]

    def delete(self, session_id: str) -> Optional[dict]:
        """Remove a session record JSON from registry without touching external media."""
        self._mem.pop(session_id, None)
        fp = self._file_for(session_id)
        raw_data: Optional[dict] = None
        if fp.exists():
            try:
                raw_data = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                raw_data = None
            fp.unlink(missing_ok=True)
        return raw_data


session_store = SessionStore()
