from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, HTTPException

from app.cache.manager import compute_line_hash, compute_subtitle_sha256
from app.config import settings
from app.nlp.phrase_heuristics import extract_heuristic_phrases
from app.nlp.tokenizer import populate_cues_tokens
from app.schemas import (
    ArticleSummary,
    CreateArticleRequest,
    Cue,
    CurateArticlesRequest,
    EchoCacheV1,
    Language,
    SessionDetailResponse,
)
from app.session_store import SessionRecord, session_store, utc_now_iso

router = APIRouter(prefix="/api/articles", tags=["articles"])

_JA_KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_EN_SENT_SPLIT_RE = re.compile(
    r"(?<!\bMr)(?<!\bMs)(?<!\bDr)(?<!\bvs)(?<!\be\.g)(?<!\bi\.e)(?<=[.!?])\s+(?=[A-Z0-9\"'“‘(\[])"
)
_JA_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*")


def detect_article_language(text: str) -> Language:
    if _JA_KANA_RE.search(text):
        return "ja"
    latin_hits = len(_LATIN_WORD_RE.findall(text))
    if latin_hits >= 3:
        return "en"
    return "ja" if any("\u4e00" <= ch <= "\u9fff" for ch in text) else "en"


def parse_markdown_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    txt = raw.replace("\r\n", "\n").lstrip("\ufeff")
    if not txt.startswith("---\n"):
        return {}, txt
    end = txt.find("\n---\n", 4)
    if end < 0:
        return {}, txt
    meta_block = txt[4:end]
    body = txt[end + 5 :].lstrip("\n")
    meta: dict[str, str] = {}
    for line in meta_block.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        clean_v = v.strip().strip("\"'")
        meta[k.strip().lower()] = clean_v
    return meta, body


def split_article_into_cues(content: str, language: Language) -> list[Cue]:
    cleaned = content.replace("\r\n", "\n").strip()
    if not cleaned:
        return []

    raw_paragraphs = [p.strip() for p in re.split(r"\n\s*\n+", cleaned) if p.strip()]
    cues: list[Cue] = []
    cue_idx = 0
    para_num = 0

    for para in raw_paragraphs:
        lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
        if not lines:
            continue

        # Check if first line is a markdown heading
        if lines[0].startswith("#"):
            heading_text = re.sub(r"^#{1,6}\s*", "", lines[0]).strip()
            if heading_text:
                para_num += 1
                cues.append(
                    Cue(
                        index=cue_idx,
                        start_ms=cue_idx * 4000,
                        end_ms=cue_idx * 4000 + 3600,
                        text=heading_text,
                        translation="",
                        speaker=f"H:{para_num}",
                        line_hash=compute_line_hash(language, heading_text),
                    )
                )
                cue_idx += 1
            lines = lines[1:]
            if not lines:
                continue

        para_num += 1
        joined_para = " ".join(lines) if language == "en" else "".join(lines)
        splitter = _EN_SENT_SPLIT_RE if language == "en" else _JA_SENT_SPLIT_RE
        sentences = [s.strip() for s in splitter.split(joined_para) if s.strip()]

        for s in sentences:
            src_text = s
            trans_text = ""
            if "|||" in s:
                left, right = s.split("|||", 1)
                src_text = left.strip()
                trans_text = right.strip()
            if not src_text:
                continue
            cues.append(
                Cue(
                    index=cue_idx,
                    start_ms=cue_idx * 4000,
                    end_ms=cue_idx * 4000 + 3600,
                    text=src_text,
                    translation=trans_text,
                    speaker=f"P{para_num}",
                    line_hash=compute_line_hash(language, src_text),
                )
            )
            cue_idx += 1

    if not cues:
        return []

    populated = populate_cues_tokens(cues, language=language)
    for cue in populated:
        if not cue.phrases:
            cue.phrases = extract_heuristic_phrases(cue.text, language=language)
    return populated


def save_active_session_context(rec: SessionRecord) -> None:
    """Persist currently active session/article snapshot so MCP / Sesame / scripts can inspect it."""
    ctx_file = settings.data_dir / "active_study_context.json"
    existing: dict[str, Any] = {}
    if ctx_file.exists():
        try:
            existing = json.loads(ctx_file.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    full_text_lines = [c.text for c in rec.data.cues[:80] if c.text.strip()]
    existing["updated_at"] = datetime.now(timezone.utc).isoformat()
    existing["active_session"] = {
        "session_id": rec.session_id,
        "title": rec.title,
        "episode": rec.episode,
        "language": rec.language,
        "source_kind": rec.source_kind,
        "cue_count": len(rec.data.cues),
        "text_excerpt": ("\n".join(full_text_lines))[:6000],
    }
    try:
        ctx_file.write_text(
            json.dumps(existing, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass


def build_or_ingest_article(
    *,
    title: str,
    content: str,
    language: Optional[Language] = None,
    source_url: str = "",
    category: str = "",
    session_id_override: Optional[str] = None,
) -> SessionRecord:
    meta, body = parse_markdown_frontmatter(content)
    eff_body = body.strip()
    if not eff_body:
        raise HTTPException(status_code=400, detail="文章正文不能为空。")

    # Infer title from frontmatter or first markdown heading if omitted
    eff_title = (title or meta.get("title") or "").strip()
    if not eff_title:
        first_line = eff_body.splitlines()[0].strip()
        if first_line.startswith("#"):
            eff_title = re.sub(r"^#{1,6}\s*", "", first_line).strip()
        else:
            eff_title = first_line[:42] + ("…" if len(first_line) > 42 else "")

    lang_hint = language or meta.get("language")
    if lang_hint in ("ja", "en"):
        eff_lang: Language = "en" if lang_hint == "en" else "ja"
    else:
        eff_lang = detect_article_language(eff_body)

    eff_url = (source_url or meta.get("url") or meta.get("source_url") or "").strip()
    eff_cat = (category or meta.get("category") or "精读短文").strip()

    content_hash = hashlib.sha256(eff_body.encode("utf-8")).hexdigest()[:12]
    sid = session_id_override or f"art_{content_hash}"

    articles_dir = settings.data_dir / "articles"
    articles_dir.mkdir(parents=True, exist_ok=True)
    cache_fp = (articles_dir / f"{sid}.echo.cache.json").resolve()
    meta_fp = (articles_dir / f"{sid}.meta.json").resolve()

    existing_rec = session_store.get(sid)
    if existing_rec is not None and existing_rec.data.cues and cache_fp.exists():
        existing_rec.title = eff_title
        existing_rec.episode = eff_cat
        existing_rec.updated_at = utc_now_iso()
        session_store.upsert(existing_rec)
        return existing_rec

    cues = split_article_into_cues(eff_body, eff_lang)
    if not cues:
        raise HTTPException(status_code=400, detail="未能从正文中提取到有效句子。")

    cache_data = EchoCacheV1(
        schema_version="1.0",
        language=eff_lang,
        source_video="",
        source_subtitle=eff_url,
        subtitle_sha256=compute_subtitle_sha256(cues, eff_lang),
        time_offset_ms=0,
        generated_by="echo-article-v1",
        cues=cues,
    )
    cache_fp.write_text(
        json.dumps(cache_data.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    meta_fp.write_text(
        json.dumps(
            {
                "session_id": sid,
                "title": eff_title,
                "language": eff_lang,
                "source_url": eff_url,
                "category": eff_cat,
                "updated_at": utc_now_iso(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    rec = SessionRecord(
        session_id=sid,
        title=eff_title,
        episode=eff_cat,
        language=eff_lang,
        source_kind="article",
        video_path=None,
        subtitle_path=None,
        cache_path=str(cache_fp),
        cache_hit=True,
        enriched=False,
        data=cache_data,
        updated_at=utc_now_iso(),
    )
    session_store.upsert(rec)
    return rec


def discover_external_markdown_articles() -> None:
    """Auto-ingest any .md / .txt files dropped into .data/articles/ by Codex or scheduled scripts."""
    articles_dir = settings.data_dir / "articles"
    if not articles_dir.exists():
        return
    for fp in sorted(articles_dir.glob("*")):
        if not fp.is_file() or fp.suffix.lower() not in (".md", ".txt"):
            continue
        stem_hash = hashlib.sha256(fp.name.encode("utf-8")).hexdigest()[:10]
        sid = f"art_drop_{stem_hash}"
        cache_fp = articles_dir / f"{sid}.echo.cache.json"
        if cache_fp.exists() and cache_fp.stat().st_mtime >= fp.stat().st_mtime:
            continue
        try:
            raw = fp.read_text(encoding="utf-8")
            if raw.strip():
                meta, _ = parse_markdown_frontmatter(raw)
                build_or_ingest_article(
                    title=meta.get("title") or fp.stem,
                    content=raw,
                    session_id_override=sid,
                )
        except Exception:
            continue


@router.get("", response_model=list[ArticleSummary])
def list_articles() -> list[ArticleSummary]:
    discover_external_markdown_articles()
    articles_dir = settings.data_dir / "articles"
    if not articles_dir.exists():
        return []

    out: list[ArticleSummary] = []
    for meta_fp in articles_dir.glob("*.meta.json"):
        try:
            meta = json.loads(meta_fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        sid = str(meta.get("session_id") or "").strip()
        if not sid:
            continue
        cache_fp = articles_dir / f"{sid}.echo.cache.json"
        if not cache_fp.exists():
            continue
        try:
            cache_data = EchoCacheV1.model_validate(
                json.loads(cache_fp.read_text(encoding="utf-8"))
            )
        except Exception:
            continue

        # Ensure session_store also has it ready for instant /api/sessions/{sid} open
        if session_store.get(sid) is None:
            session_store.upsert(
                SessionRecord(
                    session_id=sid,
                    title=str(meta.get("title") or sid),
                    episode=str(meta.get("category") or "精读短文"),
                    language=cache_data.language,
                    source_kind="article",
                    video_path=None,
                    subtitle_path=None,
                    cache_path=str(cache_fp.resolve()),
                    cache_hit=True,
                    enriched=False,
                    data=cache_data,
                    updated_at=str(meta.get("updated_at") or utc_now_iso()),
                )
            )

        full_str = " ".join(c.text for c in cache_data.cues)
        word_cnt = (
            len(_LATIN_WORD_RE.findall(full_str))
            if cache_data.language == "en"
            else sum(len(c.text) for c in cache_data.cues)
        )
        preview = " ".join(c.text for c in cache_data.cues[:2])[:140]
        out.append(
            ArticleSummary(
                session_id=sid,
                title=str(meta.get("title") or sid),
                language=cache_data.language,
                source_url=str(meta.get("source_url") or cache_data.source_subtitle or ""),
                category=str(meta.get("category") or "精读短文"),
                cue_count=len(cache_data.cues),
                word_count=word_cnt,
                preview=preview,
                updated_at=str(meta.get("updated_at") or ""),
            )
        )

    out.sort(key=lambda a: a.updated_at, reverse=True)
    return out


@router.post("", response_model=SessionDetailResponse)
def create_article_session(req: CreateArticleRequest) -> SessionDetailResponse:
    rec = build_or_ingest_article(
        title=req.title,
        content=req.content,
        language=req.language,
        source_url=req.source_url,
        category=req.category,
    )
    save_active_session_context(rec)
    return SessionDetailResponse(
        session_id=rec.session_id,
        title=rec.title,
        episode=rec.episode,
        media_url=None,
        source_kind="article",
        cache_hit=rec.cache_hit,
        enriched=rec.enriched,
        cache_path=rec.cache_path,
        warnings=[],
        collection_title="",
        siblings=[],
        data=rec.data,
    )


@router.post("/curate", response_model=list[ArticleSummary])
async def curate_articles_endpoint(req: CurateArticlesRequest) -> list[ArticleSummary]:
    from app.media.article_curator import curate_fresh_english_articles

    records = await curate_fresh_english_articles(count=max(1, min(5, req.count)))
    if not records:
        raise HTTPException(
            status_code=502,
            detail="未能从英文信源拉取到新文章，请检查网络或在 curator_config.json 中调整订阅源。",
        )
    return list_articles()
