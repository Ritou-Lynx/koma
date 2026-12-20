from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from app.cache.manager import compute_line_hash
from app.config import settings
from app.schemas import (
    BookmarkItem,
    ChatMessageItem,
    FlashcardRating,
    KnowledgeNoteExample,
    KnowledgeNoteItem,
    Language,
    SaveCueDiscussionRequest,
    SaveKnowledgeNoteRequest,
    StudyEventRequest,
    UpsertBookmarkRequest,
)


def _merge_usage_notes(existing: str, *parts: str) -> str:
    """Merge non-duplicate usage note segments or lines without losing existing notes."""
    current = (existing or "").strip()
    for part in parts:
        clean = (part or "").strip()
        if not clean:
            continue
        if not current:
            current = clean
            continue
        if clean in current:
            continue
        existing_lines = {ln.strip() for ln in current.splitlines() if ln.strip()}
        new_lines = [
            ln.strip()
            for ln in clean.splitlines()
            if ln.strip() and ln.strip() not in existing_lines
        ]
        if new_lines:
            current = f"{current}\n" + "\n".join(new_lines)
    return current


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _local_date_str(dt: Optional[datetime] = None) -> str:
    return (dt or datetime.now()).strftime("%Y-%m-%d")


_EN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
_JA_CONTENT_RE = re.compile(r"[\u4e00-\u9fff\u30a1-\u30fc]{2,}|[\u4e00-\u9fff][\u3041-\u309f]{0,3}")


_EN_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "are", "was", "were",
    "have", "has", "had", "not", "but", "what", "all", "can", "her", "his",
    "they", "from", "she", "out", "about", "who", "get", "just", "when", "your",
}


def _extract_unique_lemmas_from_texts(texts_with_lang: list[tuple[str, str]]) -> set[str]:
    """
    Extract unique content-word lemmas ONLY from lines actually listened to or studied.
    Uses SudachiPy content POS + dictionary_form() for Japanese and lemmatized content words for English.
    """
    from app.nlp.tokenizer import _get_sudachi, _lemmatize_english

    sudachi_tok, sudachi_mode = _get_sudachi()
    vocab: set[str] = set()

    for text, lang in texts_with_lang:
        if not text or not text.strip():
            continue
        if lang == "en":
            for m in _EN_WORD_RE.finditer(text):
                raw_w = m.group(0).lower()
                if len(raw_w) < 2 or raw_w in _EN_STOPWORDS:
                    continue
                lemma, _ = _lemmatize_english(raw_w)
                if len(lemma) >= 2 and lemma not in _EN_STOPWORDS:
                    vocab.add(lemma)
        else:
            if sudachi_tok is not None and sudachi_mode is not None:
                try:
                    for morph in sudachi_tok.tokenize(text, sudachi_mode):
                        pos0 = morph.part_of_speech()[0]
                        if pos0 in ("名詞", "動詞", "形容詞", "形状詞", "副詞"):
                            pos1 = morph.part_of_speech()[1] if len(morph.part_of_speech()) > 1 else ""
                            if pos1 in ("数詞", "非自立可能"):
                                continue
                            lemma = (morph.dictionary_form() or morph.surface()).strip()
                            if lemma:
                                vocab.add(lemma)
                    continue
                except Exception:
                    pass
            for m in _JA_CONTENT_RE.finditer(text):
                vocab.add(m.group(0))

    return vocab


class StudyLogger:
    """
    SQLite-backed local study ledger, sentence/vocabulary bookmark store,
    and structured grammar/expression knowledge notebook.
    """

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self._explicit_db_path = db_path
        self._initialized_paths: set[Path] = set()

    @property
    def db_path(self) -> Path:
        return self._explicit_db_path or (settings.data_dir / "study.sqlite")

    def _connect(self) -> sqlite3.Connection:
        path = self.db_path
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        if path not in self._initialized_paths or not path.exists():
            self._init_schema(conn)
            self._initialized_paths.add(path)
        return conn

    @staticmethod
    def _init_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS study_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                session_id TEXT,
                language TEXT NOT NULL DEFAULT 'ja',
                surface TEXT,
                reading TEXT,
                meaning TEXT,
                cue_text TEXT,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_study_events_type_created
                ON study_events (event_type, created_at DESC);

            CREATE TABLE IF NOT EXISTS bookmarks (
                key TEXT PRIMARY KEY,
                language TEXT NOT NULL,
                surface TEXT NOT NULL,
                reading TEXT NOT NULL DEFAULT '',
                meaning TEXT NOT NULL DEFAULT '',
                cue_text TEXT NOT NULL DEFAULT '',
                context_surface TEXT NOT NULL DEFAULT '',
                usage_note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                srs_reps INTEGER NOT NULL DEFAULT 0,
                srs_interval_days REAL NOT NULL DEFAULT 0.0,
                srs_ease REAL NOT NULL DEFAULT 2.5,
                next_review_at TEXT NOT NULL DEFAULT '',
                last_reviewed_at TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_bookmarks_created
                ON bookmarks (created_at DESC);

            CREATE TABLE IF NOT EXISTS knowledge_notes (
                note_id TEXT PRIMARY KEY,
                language TEXT NOT NULL DEFAULT 'ja',
                title TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                examples_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_knowledge_notes_updated
                ON knowledge_notes (updated_at DESC);

            CREATE TABLE IF NOT EXISTS word_context_cache (
                cache_key TEXT PRIMARY KEY,
                language TEXT NOT NULL,
                surface TEXT NOT NULL,
                lemma TEXT NOT NULL DEFAULT '',
                reading TEXT NOT NULL DEFAULT '',
                context_meaning_zh TEXT NOT NULL DEFAULT '',
                context_note TEXT NOT NULL DEFAULT '',
                provider TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_word_context_lemma
                ON word_context_cache (language, lemma);

            CREATE TABLE IF NOT EXISTS cue_discussions (
                session_id TEXT NOT NULL,
                line_hash TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'ja',
                cue_text TEXT NOT NULL DEFAULT '',
                messages_json TEXT NOT NULL DEFAULT '[]',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (session_id, line_hash)
            );

            CREATE INDEX IF NOT EXISTS idx_cue_discussions_session
                ON cue_discussions (session_id, updated_at DESC);

            CREATE TABLE IF NOT EXISTS grammar_progress (
                cluster_id TEXT PRIMARY KEY,
                mastery TEXT NOT NULL DEFAULT '未学',
                weak_sub_items_json TEXT NOT NULL DEFAULT '[]',
                note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sync_tombstones (
                entity TEXT NOT NULL,
                key TEXT NOT NULL,
                deleted_at TEXT NOT NULL,
                PRIMARY KEY (entity, key)
            );
            """
        )
        # Non-destructive migration for existing bookmarks tables
        existing_cols = {
            str(r[1]) for r in conn.execute("PRAGMA table_info(bookmarks)").fetchall()
        }
        migrations = [
            ("context_surface", "TEXT NOT NULL DEFAULT ''"),
            ("usage_note", "TEXT NOT NULL DEFAULT ''"),
            ("srs_reps", "INTEGER NOT NULL DEFAULT 0"),
            ("srs_interval_days", "REAL NOT NULL DEFAULT 0.0"),
            ("srs_ease", "REAL NOT NULL DEFAULT 2.5"),
            ("next_review_at", "TEXT NOT NULL DEFAULT ''"),
            ("last_reviewed_at", "TEXT NOT NULL DEFAULT ''"),
            ("updated_at", "TEXT NOT NULL DEFAULT ''"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE bookmarks ADD COLUMN {col_name} {col_def}")
        # Backfill updated_at for rows created before multi-device sync existed
        conn.execute(
            "UPDATE bookmarks SET updated_at = CASE "
            "WHEN last_reviewed_at != '' AND last_reviewed_at > created_at THEN last_reviewed_at "
            "ELSE created_at END WHERE updated_at = ''"
        )
        conn.commit()

    @staticmethod
    def _upsert_tombstone(
        conn: sqlite3.Connection, entity: str, key: str, deleted_at: str
    ) -> None:
        conn.execute(
            """
            INSERT INTO sync_tombstones (entity, key, deleted_at)
            VALUES (?, ?, ?)
            ON CONFLICT(entity, key) DO UPDATE SET deleted_at = excluded.deleted_at
            WHERE excluded.deleted_at > sync_tombstones.deleted_at
            """,
            (entity, key, deleted_at),
        )

    @staticmethod
    def _clear_tombstone(conn: sqlite3.Connection, entity: str, key: str) -> None:
        conn.execute(
            "DELETE FROM sync_tombstones WHERE entity = ? AND key = ?",
            (entity, key),
        )

    def log_event(self, event: StudyEventRequest) -> int:
        # Store local ISO timestamp so daily boundaries match user's local calendar day
        now = datetime.now().astimezone().isoformat()
        payload_str = json.dumps(event.payload or {}, ensure_ascii=False)
        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO study_events (
                    event_type, session_id, language, surface,
                    reading, meaning, cue_text, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_type,
                    event.session_id,
                    event.language,
                    event.surface,
                    event.reading,
                    event.meaning,
                    event.cue_text,
                    payload_str,
                    now,
                ),
            )
            # Re-lookup decay signal: looking up an already-reviewed bookmark resets it to due today
            if event.event_type == "word_lookup" and event.surface:
                surf_key = f"{event.language}:{event.surface.strip()}"
                lemma_val = str((event.payload or {}).get("lemma") or "").strip()
                lemma_key = f"{event.language}:{lemma_val}" if lemma_val else surf_key
                now_reset = _utc_now_iso()
                conn.execute(
                    """
                    UPDATE bookmarks
                    SET srs_reps = 0,
                        srs_interval_days = 0.0,
                        next_review_at = ?,
                        updated_at = ?
                    WHERE key IN (?, ?) AND srs_reps >= 1
                    """,
                    (now_reset, now_reset, surf_key, lemma_key),
                )
            conn.commit()
            return int(cur.lastrowid or 0)
        finally:
            conn.close()

    def toggle_bookmark(
        self,
        language: Language,
        surface: str,
        reading: str = "",
        meaning: str = "",
        cue_text: str = "",
        bookmarked: Optional[bool] = None,
        context_surface: str = "",
        usage_note: str = "",
    ) -> bool:
        clean_surface = surface.strip()
        if not clean_surface:
            return False

        key = f"{language}:{clean_surface}"
        now = _utc_now_iso()
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT * FROM bookmarks WHERE key = ?", (key,)
            ).fetchone()

            should_save = (not bool(existing)) if bookmarked is None else bool(bookmarked)
            if should_save:
                existing_usage = (
                    str(existing["usage_note"] or "")
                    if existing and "usage_note" in existing.keys()
                    else ""
                )
                merged_usage = _merge_usage_notes(existing_usage, usage_note)
                conn.execute(
                    """
                    INSERT INTO bookmarks (
                        key, language, surface, reading, meaning, cue_text,
                        context_surface, usage_note, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        reading = CASE WHEN excluded.reading != '' THEN excluded.reading ELSE bookmarks.reading END,
                        meaning = CASE WHEN excluded.meaning != '' THEN excluded.meaning ELSE bookmarks.meaning END,
                        cue_text = CASE WHEN excluded.cue_text != '' THEN excluded.cue_text ELSE bookmarks.cue_text END,
                        context_surface = CASE WHEN excluded.context_surface != '' THEN excluded.context_surface ELSE bookmarks.context_surface END,
                        usage_note = excluded.usage_note,
                        updated_at = excluded.updated_at
                    """,
                    (
                        key,
                        language,
                        clean_surface,
                        reading or "",
                        meaning or "",
                        cue_text or "",
                        context_surface or "",
                        merged_usage,
                        now,
                        now,
                    ),
                )
                self._clear_tombstone(conn, "bookmark", key)
                conn.commit()
                return True
            else:
                self._upsert_tombstone(conn, "bookmark", key, now)
                conn.execute("DELETE FROM bookmarks WHERE key = ?", (key,))
                conn.commit()
                return False
        finally:
            conn.close()

    def upsert_bookmark(self, req: UpsertBookmarkRequest) -> BookmarkItem:
        clean_surface = req.surface.strip()
        if not clean_surface:
            raise ValueError("surface cannot be empty")

        key = f"{req.language}:{clean_surface}"
        now = _utc_now_iso()
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT * FROM bookmarks WHERE key = ?", (key,)
            ).fetchone()
            existing_keys = existing.keys() if existing else []

            reading = req.reading.strip()
            if not reading and existing:
                reading = str(existing["reading"] or "")
            if not reading and req.language == "ja":
                reading = self._enrich_ja_phonetics(clean_surface, "")[0]

            meaning = req.meaning.strip() or (str(existing["meaning"] or "") if existing else "")
            cue_text = req.cue_text.strip() or (str(existing["cue_text"] or "") if existing else "")
            context_surface = req.context_surface.strip() or (
                str(existing["context_surface"] or "")
                if existing and "context_surface" in existing_keys
                else ""
            )

            existing_usage = (
                str(existing["usage_note"] or "")
                if existing and "usage_note" in existing_keys
                else ""
            )
            if req.replace_usage_note:
                usage_note = req.usage_note.strip()
            else:
                usage_note = _merge_usage_notes(
                    existing_usage,
                    req.usage_note,
                    req.append_note,
                )

            conn.execute(
                """
                INSERT INTO bookmarks (
                    key, language, surface, reading, meaning, cue_text,
                    context_surface, usage_note, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    reading = excluded.reading,
                    meaning = excluded.meaning,
                    cue_text = excluded.cue_text,
                    context_surface = excluded.context_surface,
                    usage_note = excluded.usage_note,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    req.language,
                    clean_surface,
                    reading,
                    meaning,
                    cue_text,
                    context_surface,
                    usage_note,
                    now,
                    now,
                ),
            )
            self._clear_tombstone(conn, "bookmark", key)
            conn.commit()
            row = conn.execute(
                "SELECT * FROM bookmarks WHERE key = ?", (key,)
            ).fetchone()
            if row is None:
                raise RuntimeError(f"failed to load upserted bookmark: {key}")
            item = self._row_to_bookmark(row, conn=conn)
            conn.commit()
            return item
        finally:
            conn.close()

    @staticmethod
    def _enrich_ja_phonetics(surface: str, raw_reading: str) -> tuple[str, str]:
        from app.nlp.tokenizer import (
            Cue,
            has_kanji,
            hiragana_to_romaji,
            katakana_to_hiragana,
            populate_cues_tokens,
        )

        clean_reading = (raw_reading or "").strip()
        if clean_reading and not has_kanji(clean_reading):
            hira = katakana_to_hiragana(clean_reading)
            return hira, hiragana_to_romaji(hira)

        if not has_kanji(surface):
            hira = katakana_to_hiragana(surface.strip())
            return hira, hiragana_to_romaji(hira)

        try:
            cue = populate_cues_tokens(
                [Cue(index=0, start_ms=0, end_ms=1000, text=surface.strip())], "ja"
            )[0]
            hira = "".join(
                tok.reading if tok.reading else katakana_to_hiragana(tok.surface)
                for tok in cue.tokens
            )
            return hira, hiragana_to_romaji(hira)
        except Exception:
            hira = katakana_to_hiragana(clean_reading)
            return hira, hiragana_to_romaji(hira)

    @classmethod
    def _row_to_bookmark(
        cls, row: sqlite3.Row, conn: Optional[sqlite3.Connection] = None
    ) -> BookmarkItem:
        lang: Language = "en" if row["language"] == "en" else "ja"
        surface = row["surface"] or ""
        reading = row["reading"] or ""
        meaning = row["meaning"] or ""
        cue_text = row["cue_text"] or ""
        romaji = ""

        if lang == "ja":
            hira, romaji = cls._enrich_ja_phonetics(surface, reading)
            if hira and hira != reading:
                reading = hira
                if conn is not None:
                    conn.execute(
                        "UPDATE bookmarks SET reading = ?, updated_at = ? WHERE key = ?",
                        (reading, _utc_now_iso(), row["key"]),
                    )

        if not meaning and not (cue_text and surface.strip() == cue_text.strip()):
            try:
                from app.nlp.dictionary import lookup_offline

                defs = lookup_offline(surface, lemma=surface, reading=reading, language=lang)
                if defs:
                    meaning = defs[0]
                    if conn is not None:
                        conn.execute(
                            "UPDATE bookmarks SET meaning = ?, updated_at = ? WHERE key = ?",
                            (meaning, _utc_now_iso(), row["key"]),
                        )
            except Exception:
                pass

        keys = row.keys()
        return BookmarkItem(
            key=row["key"],
            language=lang,
            surface=surface,
            reading=reading,
            romaji=romaji,
            meaning=meaning,
            cue_text=cue_text,
            context_surface=str(row["context_surface"] or "") if "context_surface" in keys else "",
            usage_note=str(row["usage_note"] or "") if "usage_note" in keys else "",
            created_at=row["created_at"],
            srs_reps=int(row["srs_reps"] or 0) if "srs_reps" in keys else 0,
            srs_interval_days=float(row["srs_interval_days"] or 0.0) if "srs_interval_days" in keys else 0.0,
            srs_ease=float(row["srs_ease"] or 2.5) if "srs_ease" in keys else 2.5,
            next_review_at=str(row["next_review_at"] or "") if "next_review_at" in keys else "",
            last_reviewed_at=str(row["last_reviewed_at"] or "") if "last_reviewed_at" in keys else "",
            updated_at=(
                str(row["updated_at"] or "") if "updated_at" in keys else ""
            ) or str(row["created_at"] or ""),
        )

    def list_bookmarks(self, language: Optional[Language] = None) -> list[BookmarkItem]:
        conn = self._connect()
        try:
            if language:
                rows = conn.execute(
                    "SELECT * FROM bookmarks WHERE language = ? ORDER BY created_at DESC",
                    (language,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM bookmarks ORDER BY created_at DESC"
                ).fetchall()

            items = [self._row_to_bookmark(row, conn=conn) for row in rows]
            conn.commit()
            return items
        finally:
            conn.close()

    def review_bookmark(self, key: str, rating: FlashcardRating) -> Optional[BookmarkItem]:
        """
        Update Ebbinghaus / SM-2 forgetting-curve state for a bookmarked item:
        - again (left swipe): reset reps -> 0, ease -0.2, re-due in 10 min
        - hard (down swipe): consolidate (1d if new, else interval * 1.2), ease -0.15
        - good (right swipe): advance ladder (1d -> 3d -> 7d -> interval * ease), ease +0.05
        """
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM bookmarks WHERE key = ?", (key,)
            ).fetchone()
            if not row:
                return None

            prev_reps = int(row["srs_reps"] or 0)
            prev_ivl = float(row["srs_interval_days"] or 0.0)
            prev_ease = float(row["srs_ease"] or 2.5)

            if rating == "again":
                new_reps = 0
                new_ivl = 0.0
                new_ease = max(1.3, round(prev_ease - 0.2, 2))
                next_dt = now_dt + timedelta(minutes=10)
            elif rating == "hard":
                new_ease = max(1.3, round(prev_ease - 0.15, 2))
                if prev_reps <= 0 or prev_ivl < 1.0:
                    new_reps = 1
                    new_ivl = 1.0
                else:
                    new_reps = prev_reps
                    new_ivl = round(max(1.0, prev_ivl * 1.2), 1)
                next_dt = now_dt + timedelta(days=new_ivl)
            else:  # "good"
                new_ease = min(3.0, round(prev_ease + 0.05, 2))
                new_reps = prev_reps + 1
                if new_reps == 1:
                    new_ivl = 1.0
                elif new_reps == 2:
                    new_ivl = 3.0
                elif new_reps == 3:
                    new_ivl = 7.0
                else:
                    base = max(7.0, prev_ivl)
                    new_ivl = round(min(180.0, base * new_ease), 1)
                next_dt = now_dt + timedelta(days=new_ivl)

            next_iso = next_dt.isoformat()
            conn.execute(
                """
                UPDATE bookmarks
                SET srs_reps = ?,
                    srs_interval_days = ?,
                    srs_ease = ?,
                    next_review_at = ?,
                    last_reviewed_at = ?,
                    updated_at = ?
                WHERE key = ?
                """,
                (new_reps, new_ivl, new_ease, next_iso, now_iso, now_iso, key),
            )
            conn.commit()
            updated_row = conn.execute(
                "SELECT * FROM bookmarks WHERE key = ?", (key,)
            ).fetchone()
            return self._row_to_bookmark(updated_row, conn=conn) if updated_row else None
        finally:
            conn.close()

    def save_knowledge_note(self, req: SaveKnowledgeNoteRequest) -> KnowledgeNoteItem:
        """
        Save or merge a grammar/expression knowledge point card.
        If a card with the same language + title already exists, appends the new
        sentence example so recurring encounters consolidate into one note!
        """
        clean_title = req.title.strip()
        note_id = hashlib.sha1(f"{req.language}:{clean_title}".encode("utf-8")).hexdigest()[:12]
        now = _utc_now_iso()

        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM knowledge_notes WHERE note_id = ?", (note_id,)
            ).fetchone()
            if not row and clean_title:
                row = conn.execute(
                    """
                    SELECT * FROM knowledge_notes
                    WHERE language = ? AND LOWER(TRIM(title)) = ?
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (req.language, clean_title.lower()),
                ).fetchone()
                if row:
                    note_id = row["note_id"]
                    clean_title = row["title"]

            examples: list[dict[str, str]] = []
            incoming_summary = req.summary.strip()
            summary_text = incoming_summary
            if row:
                try:
                    examples = json.loads(row["examples_json"] or "[]")
                except json.JSONDecodeError:
                    examples = []
                existing_summary = (row["summary"] or "").strip()
                if req.append:
                    if existing_summary and incoming_summary:
                        if incoming_summary in existing_summary:
                            summary_text = existing_summary
                        else:
                            summary_text = f"{existing_summary}\n\n---\n\n{incoming_summary}"
                    else:
                        summary_text = incoming_summary or existing_summary
                elif not summary_text:
                    summary_text = existing_summary

            if req.cue_text.strip():
                cue_clean = req.cue_text.strip()
                if not any(ex.get("text") == cue_clean for ex in examples):
                    examples.append(
                        {
                            "text": cue_clean,
                            "translation": req.cue_translation.strip(),
                            "source_title": req.source_title.strip(),
                        }
                    )

            conn.execute(
                """
                INSERT INTO knowledge_notes (note_id, language, title, summary, examples_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(note_id) DO UPDATE SET
                    summary = excluded.summary,
                    examples_json = excluded.examples_json,
                    updated_at = excluded.updated_at
                """,
                (
                    note_id,
                    req.language,
                    clean_title,
                    summary_text,
                    json.dumps(examples, ensure_ascii=False),
                    now,
                ),
            )
            self._clear_tombstone(conn, "knowledge_note", note_id)
            conn.commit()
            return KnowledgeNoteItem(
                note_id=note_id,
                language=req.language,
                title=clean_title,
                summary=summary_text,
                examples=[KnowledgeNoteExample(**ex) for ex in examples],
                updated_at=now,
            )
        finally:
            conn.close()

    def list_knowledge_notes(self, language: Optional[Language] = None) -> list[KnowledgeNoteItem]:
        conn = self._connect()
        try:
            if language:
                rows = conn.execute(
                    "SELECT * FROM knowledge_notes WHERE language = ? ORDER BY updated_at DESC",
                    (language,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM knowledge_notes ORDER BY updated_at DESC"
                ).fetchall()
            out: list[KnowledgeNoteItem] = []
            for r in rows:
                try:
                    exs = json.loads(r["examples_json"] or "[]")
                except json.JSONDecodeError:
                    exs = []
                out.append(
                    KnowledgeNoteItem(
                        note_id=r["note_id"],
                        language=r["language"],
                        title=r["title"],
                        summary=r["summary"] or "",
                        examples=[KnowledgeNoteExample(**e) for e in exs if isinstance(e, dict) and e.get("text")],
                        updated_at=r["updated_at"],
                    )
                )
            return out
        finally:
            conn.close()

    def delete_knowledge_note(self, note_id: str) -> None:
        conn = self._connect()
        try:
            self._upsert_tombstone(conn, "knowledge_note", note_id, _utc_now_iso())
            conn.execute("DELETE FROM knowledge_notes WHERE note_id = ?", (note_id,))
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Multi-device sync (GitHub snapshot): export / merge
    # ------------------------------------------------------------------

    def export_sync_data(self) -> dict[str, Any]:
        """Export synced entities (bookmarks, knowledge notes, grammar progress, tombstones)."""
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM bookmarks ORDER BY key").fetchall()
            bookmarks: list[dict[str, Any]] = []
            for row in rows:
                item = self._row_to_bookmark(row, conn=conn).model_dump()
                item.pop("romaji", None)
                bookmarks.append(item)
            conn.commit()

            note_rows = conn.execute(
                "SELECT * FROM knowledge_notes ORDER BY note_id"
            ).fetchall()
            notes: list[dict[str, Any]] = []
            for r in note_rows:
                try:
                    exs = json.loads(r["examples_json"] or "[]")
                except json.JSONDecodeError:
                    exs = []
                notes.append(
                    {
                        "note_id": r["note_id"],
                        "language": r["language"],
                        "title": r["title"],
                        "summary": r["summary"] or "",
                        "examples": [
                            ex for ex in exs if isinstance(ex, dict) and ex.get("text")
                        ],
                        "updated_at": r["updated_at"] or "",
                    }
                )

            grammar: list[dict[str, Any]] = []
            for r in conn.execute(
                "SELECT * FROM grammar_progress ORDER BY cluster_id"
            ).fetchall():
                try:
                    weak = json.loads(r["weak_sub_items_json"] or "[]")
                    if not isinstance(weak, list):
                        weak = []
                except json.JSONDecodeError:
                    weak = []
                grammar.append(
                    {
                        "cluster_id": r["cluster_id"],
                        "mastery": r["mastery"] or "未学",
                        "weak_sub_items": [str(x) for x in weak if str(x).strip()],
                        "note": r["note"] or "",
                        "updated_at": r["updated_at"] or "",
                    }
                )

            bm_tomb: dict[str, str] = {}
            note_tomb: dict[str, str] = {}
            for r in conn.execute("SELECT entity, key, deleted_at FROM sync_tombstones"):
                if r["entity"] == "bookmark":
                    bm_tomb[r["key"]] = r["deleted_at"]
                elif r["entity"] == "knowledge_note":
                    note_tomb[r["key"]] = r["deleted_at"]

            return {
                "bookmarks": bookmarks,
                "bookmark_tombstones": bm_tomb,
                "knowledge_notes": notes,
                "knowledge_note_tombstones": note_tomb,
                "grammar_progress": grammar,
            }
        finally:
            conn.close()

    def merge_sync_data(self, data: dict[str, Any]) -> dict[str, int]:
        """Merge a remote device snapshot into the local DB (last-write-wins by updated_at)."""
        stats = {
            "bookmarks_added": 0,
            "bookmarks_updated": 0,
            "bookmarks_deleted": 0,
            "notes_added": 0,
            "notes_updated": 0,
            "notes_deleted": 0,
            "grammar_updated": 0,
        }
        conn = self._connect()
        try:
            # ---- bookmarks: remote tombstones ----
            bm_tomb = data.get("bookmark_tombstones")
            if isinstance(bm_tomb, dict):
                for key, deleted_at in bm_tomb.items():
                    if not isinstance(key, str) or not isinstance(deleted_at, str) or not deleted_at:
                        continue
                    row = conn.execute(
                        "SELECT updated_at, created_at FROM bookmarks WHERE key = ?",
                        (key,),
                    ).fetchone()
                    if row is not None:
                        local_ts = str(row["updated_at"] or row["created_at"] or "")
                        if local_ts <= deleted_at:
                            conn.execute("DELETE FROM bookmarks WHERE key = ?", (key,))
                            stats["bookmarks_deleted"] += 1
                    self._upsert_tombstone(conn, "bookmark", key, deleted_at)

            # ---- bookmarks: remote records ----
            remote_bms = data.get("bookmarks")
            if isinstance(remote_bms, list):
                for rec in remote_bms:
                    if not isinstance(rec, dict):
                        continue
                    key = str(rec.get("key") or "").strip()
                    surface = str(rec.get("surface") or "").strip()
                    if not key or not surface:
                        continue
                    ts = str(rec.get("updated_at") or rec.get("created_at") or "")
                    tomb = conn.execute(
                        "SELECT deleted_at FROM sync_tombstones WHERE entity = 'bookmark' AND key = ?",
                        (key,),
                    ).fetchone()
                    if tomb is not None and str(tomb["deleted_at"] or "") >= ts:
                        continue
                    local = conn.execute(
                        "SELECT updated_at, created_at FROM bookmarks WHERE key = ?",
                        (key,),
                    ).fetchone()
                    lang = "en" if rec.get("language") == "en" else "ja"
                    values = (
                        key,
                        lang,
                        surface,
                        str(rec.get("reading") or ""),
                        str(rec.get("meaning") or ""),
                        str(rec.get("cue_text") or ""),
                        str(rec.get("context_surface") or ""),
                        str(rec.get("usage_note") or ""),
                        str(rec.get("created_at") or ts),
                        int(rec.get("srs_reps") or 0),
                        float(rec.get("srs_interval_days") or 0.0),
                        float(rec.get("srs_ease") or 2.5),
                        str(rec.get("next_review_at") or ""),
                        str(rec.get("last_reviewed_at") or ""),
                        ts,
                    )
                    if local is None:
                        conn.execute(
                            """
                            INSERT INTO bookmarks (
                                key, language, surface, reading, meaning, cue_text,
                                context_surface, usage_note, created_at,
                                srs_reps, srs_interval_days, srs_ease,
                                next_review_at, last_reviewed_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            values,
                        )
                        stats["bookmarks_added"] += 1
                        if tomb is not None:
                            self._clear_tombstone(conn, "bookmark", key)
                    else:
                        local_ts = str(local["updated_at"] or local["created_at"] or "")
                        if ts > local_ts:
                            conn.execute(
                                """
                                UPDATE bookmarks SET
                                    language = ?, surface = ?, reading = ?, meaning = ?,
                                    cue_text = ?, context_surface = ?, usage_note = ?,
                                    created_at = ?, srs_reps = ?, srs_interval_days = ?,
                                    srs_ease = ?, next_review_at = ?, last_reviewed_at = ?,
                                    updated_at = ?
                                WHERE key = ?
                                """,
                                (
                                    values[1], values[2], values[3], values[4],
                                    values[5], values[6], values[7], values[8],
                                    values[9], values[10], values[11], values[12],
                                    values[13], values[14], key,
                                ),
                            )
                            stats["bookmarks_updated"] += 1
                            if tomb is not None:
                                self._clear_tombstone(conn, "bookmark", key)

            # ---- knowledge notes: remote tombstones ----
            note_tomb = data.get("knowledge_note_tombstones")
            if isinstance(note_tomb, dict):
                for note_id, deleted_at in note_tomb.items():
                    if not isinstance(note_id, str) or not isinstance(deleted_at, str) or not deleted_at:
                        continue
                    row = conn.execute(
                        "SELECT updated_at FROM knowledge_notes WHERE note_id = ?",
                        (note_id,),
                    ).fetchone()
                    if row is not None and str(row["updated_at"] or "") <= deleted_at:
                        conn.execute(
                            "DELETE FROM knowledge_notes WHERE note_id = ?", (note_id,)
                        )
                        stats["notes_deleted"] += 1
                    self._upsert_tombstone(conn, "knowledge_note", note_id, deleted_at)

            # ---- knowledge notes: remote records ----
            remote_notes = data.get("knowledge_notes")
            if isinstance(remote_notes, list):
                for rec in remote_notes:
                    if not isinstance(rec, dict):
                        continue
                    note_id = str(rec.get("note_id") or "").strip()
                    title = str(rec.get("title") or "").strip()
                    if not note_id or not title:
                        continue
                    ts = str(rec.get("updated_at") or "")
                    tomb = conn.execute(
                        "SELECT deleted_at FROM sync_tombstones WHERE entity = 'knowledge_note' AND key = ?",
                        (note_id,),
                    ).fetchone()
                    if tomb is not None and str(tomb["deleted_at"] or "") >= ts:
                        continue
                    exs = rec.get("examples")
                    exs_json = json.dumps(
                        [ex for ex in exs if isinstance(ex, dict) and ex.get("text")]
                        if isinstance(exs, list)
                        else [],
                        ensure_ascii=False,
                    )
                    lang = "en" if rec.get("language") == "en" else "ja"
                    row = conn.execute(
                        "SELECT updated_at FROM knowledge_notes WHERE note_id = ?",
                        (note_id,),
                    ).fetchone()
                    if row is None:
                        conn.execute(
                            """
                            INSERT INTO knowledge_notes
                                (note_id, language, title, summary, examples_json, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                note_id,
                                lang,
                                title,
                                str(rec.get("summary") or ""),
                                exs_json,
                                ts,
                            ),
                        )
                        stats["notes_added"] += 1
                        if tomb is not None:
                            self._clear_tombstone(conn, "knowledge_note", note_id)
                    elif ts > str(row["updated_at"] or ""):
                        conn.execute(
                            """
                            UPDATE knowledge_notes
                            SET language = ?, title = ?, summary = ?, examples_json = ?, updated_at = ?
                            WHERE note_id = ?
                            """,
                            (
                                lang,
                                title,
                                str(rec.get("summary") or ""),
                                exs_json,
                                ts,
                                note_id,
                            ),
                        )
                        stats["notes_updated"] += 1
                        if tomb is not None:
                            self._clear_tombstone(conn, "knowledge_note", note_id)

            # ---- grammar progress ----
            remote_grammar = data.get("grammar_progress")
            if isinstance(remote_grammar, list):
                for rec in remote_grammar:
                    if not isinstance(rec, dict):
                        continue
                    cid = str(rec.get("cluster_id") or "").strip()
                    ts = str(rec.get("updated_at") or "")
                    if not cid or not ts:
                        continue
                    row = conn.execute(
                        "SELECT updated_at FROM grammar_progress WHERE cluster_id = ?",
                        (cid,),
                    ).fetchone()
                    if row is not None and str(row["updated_at"] or "") >= ts:
                        continue
                    weak = rec.get("weak_sub_items")
                    weak_list = (
                        [str(x).strip() for x in weak if str(x).strip()]
                        if isinstance(weak, list)
                        else []
                    )
                    conn.execute(
                        """
                        INSERT INTO grammar_progress
                            (cluster_id, mastery, weak_sub_items_json, note, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(cluster_id) DO UPDATE SET
                            mastery = excluded.mastery,
                            weak_sub_items_json = excluded.weak_sub_items_json,
                            note = excluded.note,
                            updated_at = excluded.updated_at
                        """,
                        (
                            cid,
                            str(rec.get("mastery") or "未学"),
                            json.dumps(weak_list, ensure_ascii=False),
                            str(rec.get("note") or ""),
                            ts,
                        ),
                    )
                    stats["grammar_updated"] += 1

            conn.commit()
            return stats
        finally:
            conn.close()

    def list_cue_discussions(self, session_id: str) -> dict[str, list[ChatMessageItem]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT line_hash, messages_json
                FROM cue_discussions
                WHERE session_id = ?
                ORDER BY updated_at ASC
                """,
                (session_id,),
            ).fetchall()
            threads: dict[str, list[ChatMessageItem]] = {}
            for r in rows:
                try:
                    raw_msgs = json.loads(r["messages_json"] or "[]")
                except json.JSONDecodeError:
                    continue
                if not isinstance(raw_msgs, list):
                    continue
                parsed: list[ChatMessageItem] = []
                for item in raw_msgs:
                    if not isinstance(item, dict):
                        continue
                    text_val = str(item.get("text") or "")
                    if not text_val.strip():
                        continue
                    role_val = "user" if item.get("role") == "user" else "ai"
                    parsed.append(ChatMessageItem(role=role_val, text=text_val))
                if parsed:
                    threads[str(r["line_hash"])] = parsed
            return threads
        finally:
            conn.close()

    def save_cue_discussion(self, req: SaveCueDiscussionRequest) -> tuple[str, int]:
        lh = req.line_hash.strip() or compute_line_hash(req.language, req.cue_text)
        messages = [m for m in req.messages if m.text.strip()]
        conn = self._connect()
        try:
            if not messages:
                conn.execute(
                    "DELETE FROM cue_discussions WHERE session_id = ? AND line_hash = ?",
                    (req.session_id, lh),
                )
                if req.cue_text.strip():
                    computed_lh = compute_line_hash(req.language, req.cue_text)
                    conn.execute(
                        "DELETE FROM cue_discussions WHERE session_id = ? AND (line_hash = ? OR cue_text = ?)",
                        (req.session_id, computed_lh, req.cue_text.strip()),
                    )
                conn.commit()
                return lh, 0

            now = _utc_now_iso()
            messages_json = json.dumps(
                [m.model_dump() for m in messages], ensure_ascii=False
            )
            conn.execute(
                """
                INSERT INTO cue_discussions (
                    session_id, line_hash, language, cue_text, messages_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, line_hash) DO UPDATE SET
                    language = excluded.language,
                    cue_text = CASE WHEN excluded.cue_text != '' THEN excluded.cue_text ELSE cue_discussions.cue_text END,
                    messages_json = excluded.messages_json,
                    updated_at = excluded.updated_at
                """,
                (
                    req.session_id,
                    lh,
                    req.language,
                    req.cue_text.strip(),
                    messages_json,
                    now,
                ),
            )
            conn.commit()
            return lh, len(messages)
        finally:
            conn.close()

    def delete_cue_discussion(
        self,
        session_id: str,
        line_hash: str = "",
        cue_text: str = "",
        language: str = "ja",
    ) -> None:
        clean_lh = (line_hash or "").strip()
        clean_text = (cue_text or "").strip()
        conn = self._connect()
        try:
            if clean_lh:
                conn.execute(
                    "DELETE FROM cue_discussions WHERE session_id = ? AND line_hash = ?",
                    (session_id, clean_lh),
                )
            if clean_text:
                computed_lh = compute_line_hash(language, clean_text)
                conn.execute(
                    """
                    DELETE FROM cue_discussions
                    WHERE session_id = ?
                      AND (line_hash = ? OR cue_text = ? OR cue_text = ?)
                    """,
                    (session_id, computed_lh, clean_text, cue_text),
                )
            conn.commit()
        finally:
            conn.close()

    def get_cached_word_context(
        self, language: str, surface: str, lemma: str, cue_text: str
    ) -> Optional[dict[str, str]]:
        """
        Look up persisted AI word meaning:
        1) Exact sentence context match (language + surface + cue_hash)
        2) Reusable word-level fallback (language + lemma/surface) so repeated encounters
           across episodes cost 0 tokens and return in <2ms!
        """
        cue_hash = hashlib.sha1(cue_text.strip().encode("utf-8")).hexdigest()[:12]
        exact_key = f"{language}:{surface.strip()}:{cue_hash}"
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM word_context_cache WHERE cache_key = ?", (exact_key,)
            ).fetchone()
            if not row:
                target_lemma = (lemma or surface).strip()
                row = conn.execute(
                    """
                    SELECT * FROM word_context_cache
                    WHERE language = ? AND (lemma = ? OR surface = ?)
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (language, target_lemma, surface.strip()),
                ).fetchone()
            if not row:
                return None
            return {
                "reading": row["reading"] or "",
                "lemma": row["lemma"] or "",
                "context_meaning_zh": row["context_meaning_zh"] or "",
                "context_note": row["context_note"] or "",
                "provider": f"cache:{row['provider'] or 'ai'}",
            }
        finally:
            conn.close()

    def save_cached_word_context(
        self,
        *,
        language: str,
        surface: str,
        lemma: str,
        reading: str,
        cue_text: str,
        context_meaning_zh: str,
        context_note: str,
        provider: str,
    ) -> None:
        if not context_meaning_zh.strip():
            return
        cue_hash = hashlib.sha1(cue_text.strip().encode("utf-8")).hexdigest()[:12]
        exact_key = f"{language}:{surface.strip()}:{cue_hash}"
        now = _utc_now_iso()
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO word_context_cache (
                    cache_key, language, surface, lemma, reading,
                    context_meaning_zh, context_note, provider, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    context_meaning_zh = excluded.context_meaning_zh,
                    context_note = excluded.context_note,
                    reading = CASE WHEN excluded.reading != '' THEN excluded.reading ELSE word_context_cache.reading END,
                    provider = excluded.provider,
                    updated_at = excluded.updated_at
                """,
                (
                    exact_key,
                    language,
                    surface.strip(),
                    (lemma or surface).strip(),
                    reading or "",
                    context_meaning_zh.strip(),
                    context_note or "",
                    provider,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def list_events(
        self, limit: int = 100, event_type: Optional[str] = None
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if event_type:
                rows = conn.execute(
                    "SELECT * FROM study_events WHERE event_type = ? ORDER BY id DESC LIMIT ?",
                    (event_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM study_events ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()

            out: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                try:
                    item["payload"] = json.loads(item.pop("payload_json", "{}") or "{}")
                except json.JSONDecodeError:
                    item["payload"] = {}
                out.append(item)
            return out
        finally:
            conn.close()

    def _compute_day_exposure(
        self,
        day_rows: list[sqlite3.Row],
        day_str: str,
        all_bookmarks: list[BookmarkItem],
        all_notes: list[KnowledgeNoteItem],
    ) -> tuple[int, int, int]:
        """
        Return (unique_lines_listened, unique_words_exposed, saved_items_count) for a calendar day.
        Counts ONLY lines actually played (cue_complete) or actively studied (word_lookup / bookmark / ai_ask),
        never inflating with unplayed lines from episode_open!
        """
        studied_lines: dict[str, tuple[str, str]] = {}
        listened_line_keys: set[str] = set()

        for r in day_rows:
            ev_type = r["event_type"]
            cue_text = str(r["cue_text"] or "").strip()
            lang = "en" if r["language"] == "en" else "ja"
            sid = str(r["session_id"] or "")
            if cue_text and ev_type in ("cue_complete", "word_lookup", "bookmark_toggle", "ai_ask"):
                line_key = f"{sid}:{cue_text}"
                studied_lines[line_key] = (cue_text, lang)
                if ev_type == "cue_complete":
                    listened_line_keys.add(line_key)

        unique_lemmas = _extract_unique_lemmas_from_texts(list(studied_lines.values()))

        # Count bookmarks & knowledge notes created/updated on day_str
        bm_saved = sum(1 for b in all_bookmarks if str(b.created_at or "")[:10] == day_str)
        note_saved = sum(1 for n in all_notes if str(n.updated_at or "")[:10] == day_str)
        # Also count positive bookmark_toggle events recorded in local time on day_str
        ev_bm_keys = {
            f"{r['language']}:{r['surface']}"
            for r in day_rows
            if r["event_type"] == "bookmark_toggle" and r["surface"]
        }
        saved_count = max(bm_saved + note_saved, len(ev_bm_keys) + note_saved)

        lines_count = len(listened_line_keys) if listened_line_keys else len(studied_lines)
        return lines_count, len(unique_lemmas), saved_count

    def build_daily_summary(self, date_prefix: Optional[str] = None) -> dict[str, Any]:
        """
        Build learner-centric daily study summary:
        - 7-day exposure & lookup trend for chart rendering
        - Concrete vocabulary & grammar points learned / needing review (NO click-count fluff in Markdown)
        """
        from app.nlp.dictionary import lookup_offline
        from app.nlp.tokenizer import analyze_word_in_context

        now_dt = datetime.now()
        target_date = (date_prefix or _local_date_str(now_dt)).strip()

        conn = self._connect()
        try:
            all_recent_rows = conn.execute(
                "SELECT * FROM study_events ORDER BY id ASC"
            ).fetchall()
            bookmarks = self.list_bookmarks()
            notes = self.list_knowledge_notes()
        finally:
            conn.close()

        # Partition rows by YYYY-MM-DD
        by_day: dict[str, list[sqlite3.Row]] = {}
        for r in all_recent_rows:
            day_key = str(r["created_at"] or "")[:10]
            if day_key:
                by_day.setdefault(day_key, []).append(r)

        rows = by_day.get(target_date, [])
        if not rows and not date_prefix and all_recent_rows:
            # Fallback if stored in UTC date across midnight
            latest_day = str(all_recent_rows[-1]["created_at"] or "")[:10]
            rows = by_day.get(latest_day, [])

        episodes_map: dict[str, dict[str, Any]] = {}
        session_ids_today: set[str] = set()
        fallback_cue_texts: list[tuple[str, str]] = []

        lookup_tally: dict[str, dict[str, Any]] = {}
        phrases_count = 0
        ai_questions: list[dict[str, Any]] = []

        for r in rows:
            ev_type = r["event_type"]
            lang: Language = "en" if r["language"] == "en" else "ja"
            if r["session_id"]:
                session_ids_today.add(r["session_id"])
            if r["cue_text"]:
                fallback_cue_texts.append((r["cue_text"], lang))

            try:
                payload = json.loads(r["payload_json"] or "{}")
            except json.JSONDecodeError:
                payload = {}

            if ev_type == "episode_open":
                sid = r["session_id"] or payload.get("title") or "unknown"
                episodes_map[sid] = {
                    "session_id": r["session_id"],
                    "title": payload.get("title") or sid,
                    "language": lang,
                    "opened_at": r["created_at"],
                }
            elif ev_type == "word_lookup" and r["surface"]:
                surf = str(r["surface"]).strip()
                if surf not in lookup_tally:
                    meta = analyze_word_in_context(r["cue_text"] or surf, surf, language=lang)
                    meanings = lookup_offline(
                        surf, lemma=meta["lemma"], reading=meta["reading"], language=lang
                    )
                    lookup_tally[surf] = {
                        "surface": surf,
                        "reading": r["reading"] or meta.get("reading") or "",
                        "meaning": r["meaning"] or (meanings[0] if meanings else ""),
                        "cue_text": r["cue_text"] or "",
                        "lookup_count": 1,
                    }
                else:
                    lookup_tally[surf]["lookup_count"] += 1
            elif ev_type == "phrase_click":
                phrases_count += 1
            elif ev_type == "ai_ask":
                ai_questions.append(
                    {
                        "question": payload.get("question") or "",
                        "surface": r["surface"] or "",
                        "cue_text": r["cue_text"] or "",
                        "answer_preview": payload.get("answer_preview") or "",
                        "created_at": r["created_at"],
                    }
                )

        lines_today, words_exposed_today, saved_today = self._compute_day_exposure(
            rows, target_date, bookmarks, notes
        )

        # Build 7-day trend ending on target_date
        try:
            end_dt = datetime.strptime(target_date, "%Y-%m-%d")
        except ValueError:
            end_dt = now_dt

        daily_trend: list[dict[str, Any]] = []
        for offset in range(6, -1, -1):
            d = end_dt - timedelta(days=offset)
            d_str = d.strftime("%Y-%m-%d")
            d_rows = by_day.get(d_str, [])
            if d_str == target_date:
                d_lines = lines_today
                exposed = words_exposed_today
                d_saved = saved_today
                looked = len(lookup_tally)
            else:
                d_lines, exposed, d_saved = self._compute_day_exposure(
                    d_rows, d_str, bookmarks, notes
                )
                looked = len({str(x["surface"]).strip() for x in d_rows if x["event_type"] == "word_lookup" and x["surface"]})
            daily_trend.append(
                {
                    "date": d_str,
                    "label": d.strftime("%m/%d"),
                    "lines_listened": d_lines,
                    "words_exposed": exposed,
                    "saved_count": d_saved,
                    "words_looked_up": looked,
                }
            )

        episodes_list = list(episodes_map.values())
        review_words = sorted(
            lookup_tally.values(),
            key=lambda w: (-int(w["lookup_count"]), w["surface"]),
        )

        # Knowledge-focused Markdown digest: ONLY explicitly bookmarked items & saved knowledge notes
        # (casual un-bookmarked word clicks are excluded so the review list stays high-signal)
        md_lines: list[str] = [f"# 外语精读学习笔记（{target_date}）"]

        if episodes_list:
            sources_str = "、".join(ep["title"] for ep in episodes_list)
            md_lines.append(f"\n> 学习语料：{sources_str}")

        sentence_bms = [b for b in bookmarks if b.cue_text and b.surface == b.cue_text]
        word_bms = [b for b in bookmarks if not (b.cue_text and b.surface == b.cue_text)]

        if word_bms:
            md_lines.append("\n## 一、收藏生词与短语")
            for bm in word_bms[:20]:
                r_str = f"（{bm.reading}）" if bm.reading and bm.reading != bm.surface else ""
                m_str = f" — {bm.meaning}" if bm.meaning else ""
                md_lines.append(f"- **{bm.surface}**{r_str}{m_str}")
                if bm.cue_text:
                    md_lines.append(f"  - 原句：{bm.cue_text}")

        if notes:
            md_lines.append("\n## 二、语法与表达笔记")
            for n in notes[:10]:
                md_lines.append(f"### {n.title}")
                if n.summary:
                    md_lines.append(n.summary)
                for ex in n.examples[:4]:
                    trans = f"（{ex.translation}）" if ex.translation else ""
                    md_lines.append(f"- 例句：{ex.text}{trans}")

        if sentence_bms:
            md_lines.append("\n## 三、收藏原句")
            for sb in sentence_bms[:12]:
                m_str = f"（{sb.meaning}）" if sb.meaning else ""
                md_lines.append(f"- **{sb.surface}**{m_str}")

        if not word_bms and not notes and not sentence_bms:
            md_lines.append("\n今日暂未收藏词句或保存语法笔记。")

        return {
            "date": target_date,
            "episodes_watched": episodes_list,
            "lines_listened": lines_today,
            "words_exposed": words_exposed_today,
            "saved_today": saved_today,
            "words_looked_up": sum(int(w["lookup_count"]) for w in review_words),
            "phrases_clicked": phrases_count,
            "ai_questions_count": len(ai_questions),
            "bookmarks_total": len(bookmarks),
            "daily_trend": daily_trend,
            "review_words": review_words,
            "knowledge_notes": notes,
            "recent_questions": list(reversed(ai_questions[-8:])),
            "markdown_digest": "\n".join(md_lines),
        }

    def get_grammar_progress_map(self) -> dict[str, dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM grammar_progress").fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                try:
                    weak = json.loads(r["weak_sub_items_json"] or "[]")
                    if not isinstance(weak, list):
                        weak = []
                except json.JSONDecodeError:
                    weak = []
                out[str(r["cluster_id"])] = {
                    "mastery": str(r["mastery"] or "未学"),
                    "weak_sub_items": [str(x) for x in weak if str(x).strip()],
                    "note": str(r["note"] or ""),
                    "updated_at": str(r["updated_at"] or ""),
                }
            return out
        finally:
            conn.close()

    def upsert_grammar_progress(
        self,
        cluster_id: str,
        mastery: Optional[str] = None,
        weak_sub_items: Optional[list[str]] = None,
        note: Optional[str] = None,
    ) -> dict[str, Any]:
        cid = cluster_id.strip()
        now = _utc_now_iso()
        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT * FROM grammar_progress WHERE cluster_id = ?", (cid,)
            ).fetchone()
            cur_mastery = str(existing["mastery"]) if existing else "未学"
            cur_note = str(existing["note"]) if existing else ""
            try:
                cur_weak = json.loads(existing["weak_sub_items_json"]) if existing else []
            except Exception:
                cur_weak = []

            new_mastery = mastery if mastery in ("未学", "模糊", "掌握") else cur_mastery
            new_weak = (
                [str(x).strip() for x in weak_sub_items if str(x).strip()]
                if weak_sub_items is not None
                else cur_weak
            )
            new_note = note.strip() if note is not None else cur_note

            conn.execute(
                """
                INSERT INTO grammar_progress (cluster_id, mastery, weak_sub_items_json, note, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cluster_id) DO UPDATE SET
                    mastery = excluded.mastery,
                    weak_sub_items_json = excluded.weak_sub_items_json,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (cid, new_mastery, json.dumps(new_weak, ensure_ascii=False), new_note, now),
            )
            conn.commit()
            return {
                "cluster_id": cid,
                "mastery": new_mastery,
                "weak_sub_items": new_weak,
                "note": new_note,
                "updated_at": now,
            }
        finally:
            conn.close()


def write_feishu_inbox_markdown(subject: str, body_lines: list[str], date_str: Optional[str] = None) -> Optional[str]:
    """
    If a local feishu-study/inbox directory exists on this host, write a TUTOR_RULES-compatible
    study result file (【学习结果】YYYY-MM-DD <科目>) without overwriting existing files.
    """
    inbox_dir = settings.resolved_feishu_inbox_dir()
    if inbox_dir is None:
        return None
    now = datetime.now()
    d_str = (date_str or now.strftime("%Y-%m-%d")).strip()
    stamp = now.strftime("%H%M%S")
    fname = f"{d_str}-{stamp}-echo.md"
    target = inbox_dir / fname
    suffix = 1
    while target.exists():
        target = inbox_dir / f"{d_str}-{stamp}-{suffix}-echo.md"
        suffix += 1
    header = f"【学习结果】{d_str} {subject.strip()}"
    content = "\n".join([header, *body_lines]).strip() + "\n"
    target.write_text(content, encoding="utf-8")
    return str(target)


study_logger = StudyLogger()
