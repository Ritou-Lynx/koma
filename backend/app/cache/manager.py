from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from app.config import settings
from app.schemas import Cue, EchoCacheV1


def compute_line_hash(language: str, text: str) -> str:
    """Compute stable SHA-256 fingerprint for an individual cue line."""
    payload = f"{language}:{text.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_subtitle_sha256(cues: list[Cue], language: str) -> str:
    """Compute deterministic SHA-256 across normalized cue texts and timestamps."""
    hasher = hashlib.sha256()
    hasher.update(f"echo-v1|{language}\n".encode("utf-8"))
    for cue in cues:
        norm_text = " ".join(cue.text.strip().split())
        hasher.update(f"{cue.start_ms}:{cue.end_ms}:{norm_text}\n".encode("utf-8"))
    return hasher.hexdigest()


def _strip_cache_suffix(p: Path) -> str:
    name = p.name
    if name.lower().endswith(".echo.cache.json"):
        return name[: -len(".echo.cache.json")]
    return p.stem


def companion_cache_path(
    video_path: Optional[str], subtitle_path: Optional[str] = None
) -> Optional[Path]:
    """
    Resolve companion .echo.cache.json path:
    1) <video_dir>/<video_stem>.echo.cache.json if video_path is provided
    2) <subtitle_dir>/<subtitle_stem>.echo.cache.json if subtitle_path is provided
    """
    if video_path and str(video_path).strip():
        vp = Path(video_path)
        stem = _strip_cache_suffix(vp)
        return vp.with_name(f"{stem}.echo.cache.json")

    if subtitle_path and str(subtitle_path).strip():
        sp = Path(subtitle_path)
        stem = _strip_cache_suffix(sp)
        return sp.with_name(f"{stem}.echo.cache.json")

    return None


def merge_preserved_cues(old_cache: EchoCacheV1, new_cues: list[Cue]) -> tuple[list[Cue], int]:
    """
    Reuse `tokens` and `phrases` from `old_cache` for unchanged sentences matched by `line_hash`.
    Returns (merged_cues, reused_count).
    """
    lang = old_cache.language
    old_by_hash: dict[str, Cue] = {}

    for oc in old_cache.cues:
        lh = oc.line_hash or compute_line_hash(lang, oc.text)
        existing = old_by_hash.get(lh)
        # Prefer an entry that already has enriched phrases/tokens if duplicate lines exist
        if existing is None or (not existing.phrases and oc.phrases) or (
            not existing.tokens and oc.tokens
        ):
            old_by_hash[lh] = oc

    merged: list[Cue] = []
    reused_count = 0

    for idx, nc in enumerate(new_cues):
        lh = compute_line_hash(lang, nc.text)
        updated = nc.model_copy(deep=True)
        updated.index = idx
        updated.line_hash = lh

        matched = old_by_hash.get(lh)
        if matched is not None:
            if matched.tokens:
                updated.tokens = [tok.model_copy(deep=True) for tok in matched.tokens]
            if matched.phrases:
                updated.phrases = [ph.model_copy(deep=True) for ph in matched.phrases]
            if not updated.translation and matched.translation:
                updated.translation = matched.translation
            reused_count += 1

        merged.append(updated)

    return merged, reused_count


class CacheManager:
    """Permanent .echo.cache.json v1 manager backed by companion files + SQLite content-hash index."""

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self._custom_data_dir = data_dir

    @property
    def data_dir(self) -> Path:
        base = self._custom_data_dir or settings.data_dir
        base.mkdir(parents=True, exist_ok=True)
        return base

    @property
    def db_path(self) -> Path:
        return self.data_dir / "cache_index.sqlite"

    def _ensure_db(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cache_index (
                    subtitle_sha256 TEXT PRIMARY KEY,
                    cache_path TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'ja',
                    source_video TEXT NOT NULL DEFAULT '',
                    source_subtitle TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def _upsert_index(self, data: EchoCacheV1, cache_path: Path) -> None:
        if not data.subtitle_sha256:
            return
        self._ensure_db()
        now_iso = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                """
                INSERT INTO cache_index (
                    subtitle_sha256, cache_path, language, source_video, source_subtitle, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(subtitle_sha256) DO UPDATE SET
                    cache_path = excluded.cache_path,
                    language = excluded.language,
                    source_video = excluded.source_video,
                    source_subtitle = excluded.source_subtitle,
                    updated_at = excluded.updated_at
                """,
                (
                    data.subtitle_sha256,
                    str(cache_path.resolve()),
                    data.language,
                    data.source_video,
                    data.source_subtitle,
                    now_iso,
                ),
            )
            conn.commit()

    def _lookup_index(self, subtitle_sha256: str) -> Optional[Path]:
        if not subtitle_sha256 or not self.db_path.exists():
            return None
        self._ensure_db()
        with closing(sqlite3.connect(self.db_path)) as conn:
            cur = conn.execute(
                "SELECT cache_path FROM cache_index WHERE subtitle_sha256 = ?",
                (subtitle_sha256,),
            )
            row = cur.fetchone()
            if row and row[0]:
                return Path(row[0])
        return None

    def load_file(self, path: str | Path) -> Optional[EchoCacheV1]:
        fp = Path(path)
        if not fp.exists() or not fp.is_file():
            return None
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            cache = EchoCacheV1.model_validate(raw)
            for idx, cue in enumerate(cache.cues):
                cue.index = idx
                if not cue.line_hash:
                    cue.line_hash = compute_line_hash(cache.language, cue.text)
            if not cache.subtitle_sha256 and cache.cues:
                cache.subtitle_sha256 = compute_subtitle_sha256(cache.cues, cache.language)
            return cache
        except Exception:
            return None

    def _resolve_default_save_path(self, data: EchoCacheV1) -> Path:
        # Use companion path only if source_video or source_subtitle carries a real directory path
        for candidate in (data.source_video, data.source_subtitle):
            if candidate:
                cp = Path(candidate)
                if cp.is_absolute() or (cp.parent != Path(".") and cp.parent.exists()):
                    comp = companion_cache_path(
                        data.source_video if candidate == data.source_video else None,
                        data.source_subtitle if candidate == data.source_subtitle else None,
                    )
                    if comp is not None:
                        return comp

        caches_dir = self.data_dir / "caches"
        caches_dir.mkdir(parents=True, exist_ok=True)
        sha = data.subtitle_sha256 or compute_subtitle_sha256(data.cues, data.language)
        return caches_dir / f"{sha}.echo.cache.json"

    def save(self, data: EchoCacheV1, target_path: Optional[Path] = None) -> Path:
        """Populate missing line_hash/subtitle_sha256, write .echo.cache.json, and update SQLite index."""
        for idx, cue in enumerate(data.cues):
            cue.index = idx
            if not cue.line_hash:
                cue.line_hash = compute_line_hash(data.language, cue.text)

        if not data.subtitle_sha256:
            data.subtitle_sha256 = compute_subtitle_sha256(data.cues, data.language)

        out_path = Path(target_path) if target_path is not None else self._resolve_default_save_path(data)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        out_path.write_text(
            json.dumps(data.model_dump(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        resolved = out_path.resolve()
        self._upsert_index(data, resolved)
        return resolved

    def find_cached(
        self,
        video_path: Optional[str] = None,
        subtitle_sha256: Optional[str] = None,
        explicit_cache_path: Optional[str] = None,
    ) -> tuple[Optional[EchoCacheV1], Optional[Path]]:
        """
        Locate an existing .echo.cache.json without invoking any LLM:
        1) explicit_cache_path if provided and exists
        2) companion <video_stem>.echo.cache.json next to video_path (verified against subtitle_sha256 when given)
        3) SQLite index lookup by subtitle_sha256 (survives folder/drive relocation)
        """
        # 1. Explicit cache path
        if explicit_cache_path:
            ep = Path(explicit_cache_path)
            loaded = self.load_file(ep)
            if loaded is not None:
                resolved = ep.resolve()
                self._upsert_index(loaded, resolved)
                return loaded, resolved

        # 2. Companion cache next to video_path
        if video_path:
            comp = companion_cache_path(video_path)
            if comp is not None and comp.exists():
                loaded = self.load_file(comp)
                if loaded is not None:
                    if subtitle_sha256 is None or not loaded.subtitle_sha256 or (
                        loaded.subtitle_sha256 == subtitle_sha256
                    ):
                        resolved = comp.resolve()
                        self._upsert_index(loaded, resolved)
                        return loaded, resolved

        # 3. SQLite index lookup by subtitle_sha256 (cross-folder / cross-drive hit)
        if subtitle_sha256:
            indexed_path = self._lookup_index(subtitle_sha256)
            if indexed_path is not None and indexed_path.exists():
                loaded = self.load_file(indexed_path)
                if loaded is not None:
                    return loaded, indexed_path.resolve()

            fallback_path = self.data_dir / "caches" / f"{subtitle_sha256}.echo.cache.json"
            if fallback_path.exists():
                loaded = self.load_file(fallback_path)
                if loaded is not None:
                    resolved = fallback_path.resolve()
                    self._upsert_index(loaded, resolved)
                    return loaded, resolved

        return None, None

    def merge_preserved_cues(
        self, old_cache: EchoCacheV1, new_cues: list[Cue]
    ) -> tuple[list[Cue], int]:
        return merge_preserved_cues(old_cache, new_cues)

    def remove_index_by_path(self, cache_path: str | Path) -> None:
        if not self.db_path.exists():
            return
        resolved = str(Path(cache_path).resolve())
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("DELETE FROM cache_index WHERE cache_path = ?", (resolved,))
            conn.commit()


cache_manager = CacheManager()
