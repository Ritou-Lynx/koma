from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.config import settings
from app.schemas import Cue


class RuleFeedbackStore:
    """
    Append-only JSONL ledger recording single-cue corrections & AI discussion conclusions
    during internal testing, so recurring tokenization/reading/phrase edge cases can be
    promoted into deterministic local rules in batch.
    """

    def __init__(
        self,
        custom_dir: Optional[Path] = None,
        file_path: Optional[Path] = None,
    ) -> None:
        self._custom_dir = custom_dir
        self._explicit_file = file_path

    @property
    def file_path(self) -> Path:
        if self._explicit_file is not None:
            self._explicit_file.parent.mkdir(parents=True, exist_ok=True)
            return self._explicit_file
        base = self._custom_dir or settings.data_dir
        base.mkdir(parents=True, exist_ok=True)
        return base / "rule_feedback.jsonl"

    def record(
        self,
        *,
        language: str,
        session_id: Optional[str],
        cue_index: int,
        before_cue: Cue,
        after_cue: Cue,
        instruction: str,
        discussion: list[dict[str, str]],
        provider: str,
    ) -> None:
        entry = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "language": language,
            "session_id": session_id,
            "cue_index": cue_index,
            "cue_text": after_cue.text,
            "instruction": instruction,
            "discussion": discussion[-6:],
            "provider": provider,
            "before_tokens": [t.model_dump() for t in before_cue.tokens],
            "after_tokens": [t.model_dump() for t in after_cue.tokens],
            "before_phrases": [p.model_dump() for p in before_cue.phrases],
            "after_phrases": [p.model_dump() for p in after_cue.phrases],
        }
        with self.file_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def list_entries(self, limit: int = 100) -> list[dict[str, Any]]:
        fp = self.file_path
        if not fp.exists():
            return []
        lines = fp.read_text(encoding="utf-8").splitlines()
        out: list[dict[str, Any]] = []
        for ln in reversed(lines):
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
            if len(out) >= limit:
                break
        return out

    def count(self) -> int:
        fp = self.file_path
        if not fp.exists():
            return 0
        return sum(1 for ln in fp.read_text(encoding="utf-8").splitlines() if ln.strip())


rule_feedback_store = RuleFeedbackStore()
