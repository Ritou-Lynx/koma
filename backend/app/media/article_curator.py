from __future__ import annotations

import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional

import httpx

from app.api.articles import build_or_ingest_article, save_active_session_context
from app.config import settings
from app.session_store import SessionRecord
from app.study.logger import study_logger

DEFAULT_FEEDS: list[dict[str, str]] = [
    {
        "name": "The Verge AI",
        "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
    },
    {
        "name": "TechCrunch AI",
        "url": "https://techcrunch.com/category/artificial-intelligence/feed/",
    },
    {
        "name": "OpenAI News",
        "url": "https://openai.com/news/rss.xml",
    },
    {
        "name": "Simon Willison",
        "url": "https://simonwillison.net/atom/everything/",
    },
    {
        "name": "MIT Tech Review AI",
        "url": "https://www.technologyreview.com/topic/artificial-intelligence/feed",
    },
]

DEFAULT_INTEREST_KEYWORDS: list[str] = [
    "voice",
    "audio",
    "speech",
    "realtime",
    "conversation",
    "conversational",
    "agent",
    "product",
    "evaluation",
    "benchmark",
    "feedback",
    "user",
    "interface",
    "design",
    "latency",
    "language",
    "companion",
    "assistant",
    "reasoning",
]

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
_BOILERPLATE_RE = re.compile(
    r"(?:subscribe to our newsletter|sign up for|all rights reserved|cookie policy|"
    r"terms of service|privacy policy|read more:|image credits?:|getty images|"
    r"sponsored content|advertisement)",
    re.IGNORECASE,
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
}


class _CleanParagraphExtractor(HTMLParser):
    """Extract clean prose paragraphs from HTML while ignoring nav/script/code/footer noise."""

    _SKIP_TAGS = {"script", "style", "nav", "footer", "header", "aside", "pre", "code", "svg", "figcaption", "form"}
    _BLOCK_TAGS = {"p", "blockquote"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_block = False
        self._buf: list[str] = []
        self.paragraphs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._flush()
            self._in_block = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._flush()
            self._in_block = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and self._in_block:
            self._buf.append(data)

    def _flush(self) -> None:
        if not self._buf:
            return
        raw = " ".join("".join(self._buf).split()).strip()
        self._buf.clear()
        if raw:
            self.paragraphs.append(raw)


def html_to_clean_paragraphs(raw_html: str) -> list[str]:
    if not raw_html or not raw_html.strip():
        return []
    # If plain text without <p> tags, split by double newline after stripping inline tags
    if "<p" not in raw_html.lower():
        stripped = re.sub(r"<[^>]+>", " ", raw_html)
        unescaped = html.unescape(stripped)
        paras = [" ".join(p.split()).strip() for p in re.split(r"\n\s*\n+", unescaped)]
    else:
        parser = _CleanParagraphExtractor()
        try:
            parser.feed(raw_html)
            parser._flush()
        except Exception:
            return []
        paras = parser.paragraphs

    clean_out: list[str] = []
    for p in paras:
        words = _WORD_RE.findall(p)
        # Keep genuine prose sentences (skip tiny captions, bylines, or boilerplate)
        if len(words) < 12:
            continue
        if _BOILERPLATE_RE.search(p):
            continue
        if p.count("http://") + p.count("https://") >= 2:
            continue
        clean_out.append(p)
    return clean_out


def slice_coherent_excerpt(
    paragraphs: list[str],
    min_words: int = 160,
    target_words: int = 280,
    max_words: int = 380,
) -> Optional[str]:
    """Select consecutive opening/core prose paragraphs within a comfortable 3-minute reading length."""
    if not paragraphs:
        return None
    chosen: list[str] = []
    total = 0
    for p in paragraphs:
        w_cnt = len(_WORD_RE.findall(p))
        if total + w_cnt > max_words and total >= min_words:
            break
        chosen.append(p)
        total += w_cnt
        if total >= target_words:
            break

    if total < min(90, min_words):
        return None
    return "\n\n".join(chosen)


def _local_tag_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def parse_feed_xml(xml_text: str, source_name: str = "") -> list[dict[str, str]]:
    """Parse both RSS 2.0 (<item>) and Atom (<entry>) XML feeds cleanly."""
    cleaned_xml = xml_text.lstrip("\ufeff").strip()
    if not cleaned_xml:
        return []
    try:
        root = ET.fromstring(cleaned_xml)
    except ET.ParseError:
        return []

    entries: list[dict[str, str]] = []
    for elem in root.iter():
        lname = _local_tag_name(elem.tag)
        if lname not in ("item", "entry"):
            continue

        title = ""
        link = ""
        body_candidates: list[str] = []

        for child in elem:
            cname = _local_tag_name(child.tag)
            ctext = (child.text or "").strip()
            if cname == "title" and ctext and not title:
                title = html.unescape(" ".join(ctext.split()))
            elif cname == "link":
                href = (child.attrib.get("href") or "").strip()
                rel = (child.attrib.get("rel") or "alternate").strip()
                if href and rel in ("alternate", ""):
                    link = href
                elif ctext and not link:
                    link = ctext
            elif cname in ("encoded", "content", "description", "summary") and ctext:
                body_candidates.append(ctext)

        # Prefer richest HTML body (e.g. content:encoded over short summary)
        body_candidates.sort(key=len, reverse=True)
        raw_body = body_candidates[0] if body_candidates else ""
        if title and (link or raw_body):
            entries.append(
                {
                    "title": title,
                    "url": link,
                    "raw_html": raw_body,
                    "source_name": source_name,
                }
            )
    return entries


def load_curator_config() -> dict[str, Any]:
    articles_dir = settings.data_dir / "articles"
    articles_dir.mkdir(parents=True, exist_ok=True)
    cfg_fp = articles_dir / "curator_config.json"
    if cfg_fp.exists():
        try:
            data = json.loads(cfg_fp.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "feeds": data.get("feeds") or DEFAULT_FEEDS,
                    "keywords": data.get("keywords") or DEFAULT_INTEREST_KEYWORDS,
                    "daily_count": int(data.get("daily_count") or 1),
                }
        except Exception:
            pass
    default_cfg = {
        "feeds": DEFAULT_FEEDS,
        "keywords": DEFAULT_INTEREST_KEYWORDS,
        "daily_count": 1,
    }
    try:
        cfg_fp.write_text(
            json.dumps(default_cfg, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError:
        pass
    return default_cfg


def _history_path() -> Path:
    return settings.data_dir / "articles" / "curated_history.json"


def _load_history() -> dict[str, Any]:
    fp = _history_path()
    if fp.exists():
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"seen_keys": [], "last_auto_date": ""}


def _save_history(hist: dict[str, Any]) -> None:
    fp = _history_path()
    fp.parent.mkdir(parents=True, exist_ok=True)
    hist["seen_keys"] = list(dict.fromkeys(hist.get("seen_keys") or []))[-400:]
    fp.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")


def _entry_key(title: str, url: str) -> str:
    norm = (url.strip().lower() or title.strip().lower()).encode("utf-8")
    return hashlib.sha256(norm).hexdigest()[:16]


def score_candidate_article(
    title: str,
    excerpt: str,
    keywords: list[str],
    bookmarked_en_words: set[str],
) -> float:
    text_low = f"{title} {excerpt}".lower()
    words_low = {w.lower() for w in _WORD_RE.findall(text_low)}

    # 1. Interest keyword match
    kw_hits = sum(1 for kw in keywords if kw.lower() in text_low)
    # 2. Personal vocabulary reinforcement bonus (authentic i+1 re-encounter!)
    vocab_hits = len(words_low & bookmarked_en_words)
    # 3. Ideal length bonus (~220-320 words)
    word_count = len(_WORD_RE.findall(excerpt))
    length_score = 2.0 if 180 <= word_count <= 340 else 0.8

    return kw_hits * 2.5 + vocab_hits * 3.0 + length_score


async def curate_fresh_english_articles(
    count: int = 1,
    mark_daily_auto: bool = False,
) -> list[SessionRecord]:
    """
    Fetch authentic mother-tongue tech/product/AI feeds, rank by user's interest profile &
    bookmarked vocabulary overlap, slice a clean 200-360 word reading passage, and ingest into Echo.
    """
    cfg = load_curator_config()
    feeds: list[dict[str, str]] = cfg["feeds"]
    keywords: list[str] = cfg["keywords"]
    hist = _load_history()
    seen: set[str] = set(hist.get("seen_keys") or [])

    en_bookmarks = {
        b.surface.strip().lower()
        for b in study_logger.list_bookmarks(language="en")
        if b.surface.strip()
    }

    raw_candidates: list[dict[str, str]] = []
    async with httpx.AsyncClient(
        timeout=12.0, follow_redirects=True, headers=_HEADERS
    ) as client:
        for feed in feeds:
            f_url = str(feed.get("url") or "").strip()
            f_name = str(feed.get("name") or "English Feed").strip()
            if not f_url:
                continue
            try:
                resp = await client.get(f_url)
                if resp.status_code == 200 and resp.text:
                    items = parse_feed_xml(resp.text, source_name=f_name)
                    raw_candidates.extend(items[:12])
            except Exception:
                continue

        scored: list[tuple[float, dict[str, str], str]] = []
        article_page_fetches = 0

        for cand in raw_candidates:
            ekey = _entry_key(cand["title"], cand["url"])
            if ekey in seen:
                continue

            paras = html_to_clean_paragraphs(cand["raw_html"])
            excerpt = slice_coherent_excerpt(paras)

            # If feed only gave a 1-sentence summary, fetch the article page up to 6 times
            if excerpt is None and cand["url"].startswith("http") and article_page_fetches < 6:
                article_page_fetches += 1
                try:
                    page_res = await client.get(cand["url"])
                    if page_res.status_code == 200 and page_res.text:
                        page_paras = html_to_clean_paragraphs(page_res.text)
                        excerpt = slice_coherent_excerpt(page_paras)
                except Exception:
                    pass

            if not excerpt:
                continue

            sc = score_candidate_article(
                cand["title"], excerpt, keywords, en_bookmarks
            )
            scored.append((sc, cand, excerpt))

    scored.sort(key=lambda item: item[0], reverse=True)
    picked = scored[: max(1, min(5, count))]

    created_records: list[SessionRecord] = []
    today_str = datetime.now().strftime("%Y-%m-%d")

    for _score, cand, excerpt in picked:
        ekey = _entry_key(cand["title"], cand["url"])
        seen.add(ekey)
        cat = f"{today_str} · {cand['source_name']}" if cand.get("source_name") else today_str
        rec = build_or_ingest_article(
            title=cand["title"],
            content=excerpt,
            language="en",
            source_url=cand["url"],
            category=cat,
        )
        created_records.append(rec)

    if created_records:
        save_active_session_context(created_records[0])

    hist["seen_keys"] = list(seen)
    if mark_daily_auto and created_records:
        hist["last_auto_date"] = today_str
        hist["last_auto_at"] = datetime.now(timezone.utc).isoformat()
    _save_history(hist)
    return created_records


async def ensure_today_english_article() -> list[SessionRecord]:
    """Idempotent daily renewal: fetches today's article once per calendar day if not yet fetched."""
    hist = _load_history()
    today_str = datetime.now().strftime("%Y-%m-%d")
    if hist.get("last_auto_date") == today_str:
        return []
    cfg = load_curator_config()
    daily_cnt = max(1, int(cfg.get("daily_count") or 1))
    try:
        return await curate_fresh_english_articles(count=daily_cnt, mark_daily_auto=True)
    except Exception:
        return []
