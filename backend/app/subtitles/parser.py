from __future__ import annotations

import codecs
import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.schemas import Cue, Language

try:
    from charset_normalizer import from_bytes as charset_from_bytes
except ImportError:  # pragma: no cover
    charset_from_bytes = None  # type: ignore[assignment]


# Kana ranges excluding middle dot '・' (\u30fb) which often appears in Chinese translated names
_HIRAGANA_RE = re.compile(r"[\u3041-\u3096\u3099-\u309f]")
_KATAKANA_RE = re.compile(r"[\u30a1-\u30fa\u30fc-\u30ff\uff66-\uff9f]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_LATIN_RE = re.compile(r"[A-Za-z]")

# High-signal Chinese function characters rarely standalone without kana in Japanese dialogue
_ZH_FUNCTION_CHARS = set(
    "的了吗呢吧啊呀哦喔嘛呗咱您们这那哪谁什怎没别很都就也还把被给让跟往向从比越着过么个些只次遍趟"
    "说看想去来得着过因为所以虽然但是如果已经可以什么怎么没有不是一个我们你们他们自己知道觉得"
    "妳們這那裡嗎呢吧個會對說沒還讓給從"
)

# ASS inline vector drawing mode e.g. {\p1}, {\an7\p2}, without matching \pos(...) or \pbo
_ASS_VECTOR_DRAW_RE = re.compile(r"\{[^}]*\\p[1-9]\d*(?=[\\}\s])[^}]*\}", re.IGNORECASE)
_ASS_OVERRIDE_TAG_RE = re.compile(r"\{[^}]*\}")
_HTML_TAG_RE = re.compile(r"</?[A-Za-z][^>]*>")
_VTT_INLINE_TS_RE = re.compile(r"<\d{1,2}:\d{2}(?::\d{2})?\.\d{2,3}>")
_VTT_VOICE_RE = re.compile(r"^<v(?:\.[^>\s]+)*\s+([^>]+)>(.*?)(?:</v>)?$", re.DOTALL)

ASS_NOISE_STYLE_KEYWORDS = ("sign", "title", "credit", "staff", "logo", "注释", "招牌", "屏幕", "制作", "鸣谢")
_ASS_MAIN_STYLE_KEYWORDS = ("default", "main", "dialog", "正文", "对白")
_ASS_OPED_STYLE_RE = re.compile(
    r"(?:^|[^a-z0-9])(op|ed)(?:\d*|[-_.]?(?:jp|jpn|ja|cn|chs|cht|sc|tc|zh|en|eng|romaji|kara|kanji))?(?:$|[^a-z0-9])",
    re.IGNORECASE,
)
_ASS_OPED_ZH_KEYWORDS = ("片头", "片尾", "歌词")

_SPEAKER_NOISE_WORDS = {
    "ntp",
    "comment",
    "sign",
    "signs",
    "title",
    "staff",
    "credit",
    "credits",
    "op",
    "ed",
    "default",
    "main",
    "fx",
    "karaoke",
    "特效",
    "注释",
    "招牌",
    "屏幕",
    "字幕",
    "制作",
    "0",
}

_STYLE_FOREIGN_HINTS = ("jp", "jpn", "ja", "jap", "en", "eng", "orig", "日", "英", "原文")
_STYLE_ZH_HINTS = ("cn", "chs", "cht", "sc", "tc", "zh", "chi", "gb", "big5", "中", "简", "繁", "译")


def decode_subtitle_bytes(raw: bytes) -> str:
    """Decode subtitle bytes with BOM awareness, strict UTF-8 priority, and CJK fallbacks."""
    if not raw:
        return ""

    # 1. Explicit BOM checks (check 4-byte UTF-32 before 2-byte UTF-16)
    if raw.startswith(codecs.BOM_UTF8):
        text = raw.decode("utf-8-sig")
    elif raw.startswith(codecs.BOM_UTF32_LE):
        text = raw[4:].decode("utf-32-le")
    elif raw.startswith(codecs.BOM_UTF32_BE):
        text = raw[4:].decode("utf-32-be")
    elif raw.startswith(codecs.BOM_UTF16_LE):
        text = raw[2:].decode("utf-16-le")
    elif raw.startswith(codecs.BOM_UTF16_BE):
        text = raw[2:].decode("utf-16-be")
    else:
        # Check interleaved NUL bytes for BOM-less UTF-16
        sample = raw[:256]
        if len(sample) >= 4 and b"\x00" in sample:
            even_nulls = sum(1 for b in sample[0::2] if b == 0)
            odd_nulls = sum(1 for b in sample[1::2] if b == 0)
            if odd_nulls > len(sample) // 4 and even_nulls == 0:
                return _normalize_newlines(raw.decode("utf-16-le", errors="replace"))
            if even_nulls > len(sample) // 4 and odd_nulls == 0:
                return _normalize_newlines(raw.decode("utf-16-be", errors="replace"))

        # 2. Strict UTF-8 first
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            text = _decode_with_fallbacks(raw)

    return _normalize_newlines(text.lstrip("\ufeff"))


def _decode_with_fallbacks(raw: bytes) -> str:
    # Try charset_normalizer if installed
    if charset_from_bytes is not None:
        try:
            matches = charset_from_bytes(raw)
            best = matches.best()
            if best is not None:
                candidate = str(best)
                if candidate and "\ufffd" not in candidate:
                    return candidate
        except Exception:
            pass

    # Explicit East Asian encodings fallback
    for enc in ("gb18030", "cp932", "shift_jis", "big5", "utf-16"):
        try:
            return raw.decode(enc, errors="strict")
        except UnicodeDecodeError:
            continue

    return raw.decode("utf-8", errors="replace")


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


@dataclass
class _LineLangProfile:
    kana: int
    cjk: int
    latin: int
    zh_hints: int

    @property
    def is_japanese(self) -> bool:
        return self.kana > 0

    @property
    def is_english(self) -> bool:
        return self.latin > 0 and self.kana == 0 and self.cjk == 0

    @property
    def is_chinese_candidate(self) -> bool:
        return self.kana == 0 and self.cjk > 0


def _profile_text(line: str) -> _LineLangProfile:
    kana = len(_HIRAGANA_RE.findall(line)) + len(_KATAKANA_RE.findall(line))
    cjk = len(_CJK_RE.findall(line))
    latin = len(_LATIN_RE.findall(line))
    zh_hints = sum(1 for ch in line if ch in _ZH_FUNCTION_CHARS)
    return _LineLangProfile(kana=kana, cjk=cjk, latin=latin, zh_hints=zh_hints)


def _style_lang_role(style: str) -> Optional[str]:
    """Infer 'foreign' or 'zh' from ASS Style name if obvious."""
    s = style.strip().lower()
    if not s:
        return None
    has_zh = any(tok in s for tok in _STYLE_ZH_HINTS)
    has_foreign = any(tok in s for tok in _STYLE_FOREIGN_HINTS)
    if has_zh and not has_foreign:
        return "zh"
    if has_foreign and not has_zh:
        return "foreign"
    return None


def _join_monolingual_lines(lines: list[str]) -> str:
    if not lines:
        return ""
    out = lines[0]
    for nxt in lines[1:]:
        if not nxt:
            continue
        if out and (_LATIN_RE.match(out[-1]) or out[-1].isdigit() or out[-1] in ",.;:!?"):
            out = f"{out} {nxt}"
        elif nxt and _LATIN_RE.match(nxt[0]):
            out = f"{out} {nxt}"
        else:
            out = f"{out}{nxt}"
    return out.strip()


def _split_bilingual_lines(
    raw_lines: list[str], language_hint: Optional[Language] = None
) -> tuple[str, str]:
    """
    Given lines inside a single cue (from \\N or \\n), intelligently separate
    foreign original (`text`) and Chinese translation (`translation`) regardless of order.
    If lines are monolingual wrapped text, join them cleanly with empty translation.
    """
    lines = [ln.strip() for ln in raw_lines if ln.strip()]
    if not lines:
        return "", ""
    if len(lines) == 1:
        return lines[0], ""

    profiles = [_profile_text(ln) for ln in lines]

    if len(lines) == 2:
        l0, l1 = lines[0], lines[1]
        p0, p1 = profiles[0], profiles[1]

        # 1. Japanese + Chinese (either order)
        if p0.kana > 0 and p1.kana == 0 and p1.cjk > 0:
            return l0, l1
        if p1.kana > 0 and p0.kana == 0 and p0.cjk > 0:
            return l1, l0

        # One has substantial kana, the other has Chinese grammar hints and minimal borrowed kana
        if p0.kana >= 2 and p1.kana <= 1 and p1.zh_hints > p0.zh_hints and p1.cjk > 0:
            return l0, l1
        if p1.kana >= 2 and p0.kana <= 1 and p0.zh_hints > p1.zh_hints and p0.cjk > 0:
            return l1, l0

        # All-kanji Japanese short phrase + Chinese line with clear Chinese particles
        if p0.kana == 0 and p1.kana == 0 and p0.cjk > 0 and p1.cjk > 0:
            if (language_hint == "ja" or p0.zh_hints != p1.zh_hints) and (
                p0.zh_hints > 0 or p1.zh_hints > 0
            ):
                if p0.zh_hints == 0 and p1.zh_hints > 0:
                    return l0, l1
                if p1.zh_hints == 0 and p0.zh_hints > 0:
                    return l1, l0

        # 2. English + Chinese (either order)
        if p0.latin > 0 and p0.cjk == 0 and p0.kana == 0 and p1.cjk > 0 and p1.kana == 0:
            return l0, l1
        if p1.latin > 0 and p1.cjk == 0 and p1.kana == 0 and p0.cjk > 0 and p0.kana == 0:
            return l1, l0

        # Mostly Latin (with maybe 0 CJK) vs Chinese line that happens to contain an English name/acronym
        if p0.cjk == 0 and p0.latin >= 2 and p1.cjk >= 2 and p1.kana == 0:
            return l0, l1
        if p1.cjk == 0 and p1.latin >= 2 and p0.cjk >= 2 and p0.kana == 0:
            return l1, l0

        # Otherwise it's a wrapped monolingual cue
        return _join_monolingual_lines(lines), ""

    # 3+ lines: partition foreign vs Chinese if clearly mixed
    ja_lines: list[str] = []
    en_lines: list[str] = []
    zh_lines: list[str] = []
    other_lines: list[str] = []
    for ln, pf in zip(lines, profiles):
        if pf.kana > 0:
            ja_lines.append(ln)
        elif pf.cjk > 0:
            zh_lines.append(ln)
        elif pf.latin > 0:
            en_lines.append(ln)
        else:
            other_lines.append(ln)

    if ja_lines and zh_lines and not en_lines:
        return _join_monolingual_lines(ja_lines + other_lines), _join_monolingual_lines(zh_lines)
    if en_lines and zh_lines and not ja_lines:
        return _join_monolingual_lines(en_lines + other_lines), _join_monolingual_lines(zh_lines)

    return _join_monolingual_lines(lines), ""


def _try_pair_two_cues(
    a_text: str,
    a_style: str,
    b_text: str,
    b_style: str,
) -> Optional[tuple[str, str, int]]:
    """
    Check if two single-language cues at nearly identical timestamps represent
    (foreign_text, zh_translation).
    Returns (foreign_text, translation_text, primary_idx [0 for a, 1 for b]) or None.
    """
    pa = _profile_text(a_text)
    pb = _profile_text(b_text)
    ra = _style_lang_role(a_style)
    rb = _style_lang_role(b_style)

    # Explicit style pair (e.g. Style=JP + Style=CHS)
    if ra == "foreign" and rb == "zh":
        return a_text, b_text, 0
    if rb == "foreign" and ra == "zh":
        return b_text, a_text, 1

    # Japanese + Chinese content pair
    if pa.kana > 0 and pb.kana == 0 and pb.cjk > 0:
        return a_text, b_text, 0
    if pb.kana > 0 and pa.kana == 0 and pa.cjk > 0:
        return b_text, a_text, 1

    # English + Chinese content pair
    if pa.latin > 0 and pa.cjk == 0 and pa.kana == 0 and pb.cjk > 0 and pb.kana == 0:
        return a_text, b_text, 0
    if pb.latin > 0 and pb.cjk == 0 and pb.kana == 0 and pa.cjk > 0 and pa.kana == 0:
        return b_text, a_text, 1

    # Different styles where both are kanji-only (e.g. "約束！" vs "约好了！")
    if a_style != b_style and pa.kana == 0 and pb.kana == 0 and pa.cjk > 0 and pb.cjk > 0:
        if pa.zh_hints == 0 and pb.zh_hints > 0:
            return a_text, b_text, 0
        if pb.zh_hints == 0 and pa.zh_hints > 0:
            return b_text, a_text, 1

    return None


def _is_ass_sign_or_credit_style(style: str) -> bool:
    s = style.strip().lower()
    if not s:
        return False
    if any(m in s for m in _ASS_MAIN_STYLE_KEYWORDS) and not any(
        k in s for k in ASS_NOISE_STYLE_KEYWORDS
    ):
        return False
    return any(k in s for k in ASS_NOISE_STYLE_KEYWORDS)


def _is_ass_oped_style(style: str) -> bool:
    s = style.strip().lower()
    if not s:
        return False
    if any(m in s for m in _ASS_MAIN_STYLE_KEYWORDS):
        return False
    if any(k in s for k in _ASS_OPED_ZH_KEYWORDS):
        return True
    return bool(_ASS_OPED_STYLE_RE.search(s))


def _clean_speaker(name: str) -> Optional[str]:
    cleaned = name.strip()
    if not cleaned:
        return None
    if cleaned.lower() in _SPEAKER_NOISE_WORDS:
        return None
    return cleaned


def _parse_ass_timestamp_ms(ts: str) -> Optional[int]:
    m = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2})[.:](\d{1,3})\s*$", ts)
    if not m:
        return None
    h, mnt, sec, frac = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
    frac_ms = int(round(float(f"0.{frac}") * 1000))
    return ((h * 3600) + (mnt * 60) + sec) * 1000 + frac_ms


def _parse_srt_vtt_timestamp_ms(ts: str) -> Optional[int]:
    s = ts.strip()
    m = re.match(r"^(?:(\d+):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})$", s)
    if not m:
        return None
    h = int(m.group(1)) if m.group(1) is not None else 0
    mnt = int(m.group(2))
    sec = int(m.group(3))
    frac = m.group(4).ljust(3, "0")[:3]
    return ((h * 3600) + (mnt * 60) + sec) * 1000 + int(frac)


def _clean_ass_text_keep_breaks(raw_text: str) -> str:
    # Strip ASS override tags {...}
    s = _ASS_OVERRIDE_TAG_RE.sub("", raw_text)
    # Replace \h with regular space, \N and \n with newline
    s = s.replace(r"\h", " ")
    s = s.replace(r"\N", "\n").replace(r"\n", "\n")
    s = html.unescape(s)
    # Clean horizontal whitespace inside each line
    lines = [re.sub(r"[ \t\u3000]+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def _clean_markup_text_keep_breaks(raw_text: str) -> str:
    s = _ASS_OVERRIDE_TAG_RE.sub("", raw_text)
    s = _VTT_INLINE_TS_RE.sub("", s)
    s = _HTML_TAG_RE.sub("", s)
    s = s.replace(r"\h", " ").replace(r"\N", "\n")
    s = html.unescape(s)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


@dataclass
class _RawAssEvent:
    order: int
    start_ms: int
    end_ms: int
    style: str
    speaker: Optional[str]
    text: str
    translation: str


def parse_ass(content: str, language_hint: Optional[Language] = None) -> list[Cue]:
    """Parse .ass / .ssa subtitle content with denoising and smart bilingual pairing."""
    in_events = False
    format_cols = [
        "layer",
        "start",
        "end",
        "style",
        "name",
        "marginl",
        "marginr",
        "marginv",
        "effect",
        "text",
    ]

    normal_events: list[_RawAssEvent] = []
    oped_events: list[_RawAssEvent] = []
    order_counter = 0

    for raw_line in content.split("\n"):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(";"):
            continue

        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip().lower()
            in_events = section == "events"
            continue

        if not in_events:
            continue

        lower_line = stripped.lower()
        if lower_line.startswith("format:"):
            spec = stripped.split(":", 1)[1]
            parsed_cols = [c.strip().lower() for c in spec.split(",") if c.strip()]
            if len(parsed_cols) >= 4 and "text" in parsed_cols:
                format_cols = parsed_cols
            continue

        # Explicitly ignore Comment: and anything other than Dialogue:
        if not lower_line.startswith("dialogue:"):
            continue

        payload = stripped.split(":", 1)[1].lstrip()
        parts = payload.split(",", len(format_cols) - 1)
        if len(parts) < len(format_cols):
            continue

        row = dict(zip(format_cols, parts))
        raw_text = row.get("text", "")

        # Drop vector drawing lines ({\p1}..{\p9})
        if _ASS_VECTOR_DRAW_RE.search(raw_text):
            continue

        start_ms = _parse_ass_timestamp_ms(row.get("start", ""))
        end_ms = _parse_ass_timestamp_ms(row.get("end", ""))
        if start_ms is None or end_ms is None or end_ms <= start_ms:
            continue

        style = row.get("style", "Default").strip()
        if _is_ass_sign_or_credit_style(style):
            continue

        cleaned = _clean_ass_text_keep_breaks(raw_text)
        if not cleaned:
            continue

        text_part, trans_part = _split_bilingual_lines(cleaned.split("\n"), language_hint)
        if not text_part:
            continue

        speaker = _clean_speaker(row.get("name", ""))
        ev = _RawAssEvent(
            order=order_counter,
            start_ms=start_ms,
            end_ms=end_ms,
            style=style,
            speaker=speaker,
            text=text_part,
            translation=trans_part,
        )
        order_counter += 1

        if _is_ass_oped_style(style):
            oped_events.append(ev)
        else:
            normal_events.append(ev)

    # Fallback to OP/ED lines ONLY if the entire file had no normal dialogue lines
    selected = normal_events if normal_events else oped_events
    if not selected:
        return []

    # Sort by start_ms, end_ms, original order so both interleaved and block-separated dual tracks pair up
    selected.sort(key=lambda e: (e.start_ms, e.end_ms, e.order))
    return _pair_sorted_events(selected)


def _pair_sorted_events(selected: list[_RawAssEvent]) -> list[Cue]:
    cues: list[Cue] = []
    used = [False] * len(selected)

    for i, ev in enumerate(selected):
        if used[i]:
            continue
        used[i] = True

        if not ev.translation:
            matched = False
            for j in range(i + 1, len(selected)):
                if used[j]:
                    continue
                cand = selected[j]
                if cand.start_ms - ev.start_ms > 200:
                    break
                if (
                    not cand.translation
                    and abs(cand.start_ms - ev.start_ms) <= 200
                    and abs(cand.end_ms - ev.end_ms) <= 200
                ):
                    paired = _try_pair_two_cues(ev.text, ev.style, cand.text, cand.style)
                    if paired is not None:
                        foreign_text, zh_text, primary = paired
                        primary_ev = ev if primary == 0 else cand
                        secondary_ev = cand if primary == 0 else ev
                        used[j] = True
                        cues.append(
                            Cue(
                                index=len(cues),
                                start_ms=primary_ev.start_ms,
                                end_ms=primary_ev.end_ms,
                                text=foreign_text,
                                translation=zh_text,
                                speaker=primary_ev.speaker or secondary_ev.speaker,
                            )
                        )
                        matched = True
                        break
            if matched:
                continue

        # Deduplicate exact identical duplicate lines at identical timestamp
        if (
            cues
            and cues[-1].start_ms == ev.start_ms
            and cues[-1].end_ms == ev.end_ms
            and cues[-1].text == ev.text
            and cues[-1].translation == ev.translation
        ):
            continue

        cues.append(
            Cue(
                index=len(cues),
                start_ms=ev.start_ms,
                end_ms=ev.end_ms,
                text=ev.text,
                translation=ev.translation,
                speaker=ev.speaker,
            )
        )

    for idx, cue in enumerate(cues):
        cue.index = idx
    return cues


def parse_srt(
    content: str, language_hint: Optional[Language] = None, *, original_first: bool = False
) -> list[Cue]:
    """Parse SubRip (.srt) subtitle content."""
    blocks = re.split(r"\n\s*\n", content.strip("\n") if original_first else content.strip())
    raw_events: list[_RawAssEvent] = []

    for order, block in enumerate(blocks):
        lines = [ln if original_first else ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue

        ts_idx = -1
        start_ms: Optional[int] = None
        end_ms: Optional[int] = None
        for idx, ln in enumerate(lines):
            if "-->" in ln:
                parts = ln.split("-->", 1)
                left = parts[0].strip()
                right = parts[1].strip().split()[0] if parts[1].strip() else ""
                start_ms = _parse_srt_vtt_timestamp_ms(left)
                end_ms = _parse_srt_vtt_timestamp_ms(right)
                if start_ms is not None and end_ms is not None:
                    ts_idx = idx
                    break

        if ts_idx < 0 or start_ms is None or end_ms is None or end_ms <= start_ms:
            continue

        body_lines = lines[ts_idx + 1 :]
        if original_first and len(body_lines) == 2:
            # The generated .echo.srt companion stores original and translation in this order.
            text_part, trans_part = body_lines
        else:
            cleaned = _clean_markup_text_keep_breaks("\n".join(body_lines))
            text_part, trans_part = _split_bilingual_lines(cleaned.split("\n"), language_hint)
        if not text_part:
            continue

        raw_events.append(
            _RawAssEvent(
                order=order,
                start_ms=start_ms,
                end_ms=end_ms,
                style="SRT",
                speaker=None,
                text=text_part,
                translation=trans_part,
            )
        )

    raw_events.sort(key=lambda e: (e.start_ms, e.end_ms, e.order))
    return _pair_sorted_events(raw_events)


def parse_vtt(content: str, language_hint: Optional[Language] = None) -> list[Cue]:
    """Parse WebVTT (.vtt) subtitle content."""
    blocks = re.split(r"\n\s*\n", content.strip())
    raw_events: list[_RawAssEvent] = []

    for order, block in enumerate(blocks):
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue

        first_upper = lines[0].upper()
        if first_upper.startswith("WEBVTT"):
            # Sometimes cue follows single newline after WEBVTT; check if '-->' is inside
            arrow_pos = next((i for i, l in enumerate(lines) if "-->" in l), -1)
            if arrow_pos < 0:
                continue
            lines = lines[arrow_pos:]
        elif first_upper.startswith(("NOTE", "STYLE", "REGION")):
            continue

        ts_idx = -1
        start_ms: Optional[int] = None
        end_ms: Optional[int] = None
        for idx, ln in enumerate(lines):
            if "-->" in ln:
                parts = ln.split("-->", 1)
                left = parts[0].strip()
                right = parts[1].strip().split()[0] if parts[1].strip() else ""
                start_ms = _parse_srt_vtt_timestamp_ms(left)
                end_ms = _parse_srt_vtt_timestamp_ms(right)
                if start_ms is not None and end_ms is not None:
                    ts_idx = idx
                    break

        if ts_idx < 0 or start_ms is None or end_ms is None or end_ms - start_ms < 20:
            continue

        body_raw = "\n".join(lines[ts_idx + 1 :]).strip()
        speaker: Optional[str] = None
        voice_match = _VTT_VOICE_RE.match(body_raw)
        if voice_match:
            speaker = _clean_speaker(voice_match.group(1))
            body_raw = voice_match.group(2)

        cleaned = _clean_markup_text_keep_breaks(body_raw)
        if not cleaned:
            continue

        text_part, trans_part = _split_bilingual_lines(cleaned.split("\n"), language_hint)
        if not text_part:
            continue

        raw_events.append(
            _RawAssEvent(
                order=order,
                start_ms=start_ms,
                end_ms=end_ms,
                style="VTT",
                speaker=speaker,
                text=text_part,
                translation=trans_part,
            )
        )

    raw_events.sort(key=lambda e: (e.start_ms, e.end_ms, e.order))
    return _pair_sorted_events(raw_events)


_LRC_TIME_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_LRC_OFFSET_RE = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]\s*$", re.IGNORECASE)
_LRC_INLINE_WORD_TS_RE = re.compile(r"<\d{1,3}:\d{2}(?:[.:]\d{1,3})?>")


def parse_lrc(content: str, language_hint: Optional[Language] = None) -> list[Cue]:
    """Parse LRC (.lrc) lyrics content including dual-line same-timestamp bilingual LRC."""
    offset_ms = 0
    timed_entries: list[tuple[int, int, str]] = []

    for order, raw_line in enumerate(content.split("\n")):
        stripped = raw_line.strip()
        if not stripped:
            continue

        off_m = _LRC_OFFSET_RE.match(stripped)
        if off_m:
            offset_ms = int(off_m.group(1))
            continue

        tags = list(_LRC_TIME_TAG_RE.finditer(stripped))
        if not tags:
            continue

        # Remove all leading/inline [mm:ss.xx] tags and <mm:ss.xx> word tags
        lyric = _LRC_TIME_TAG_RE.sub("", stripped)
        lyric = _LRC_INLINE_WORD_TS_RE.sub("", lyric).strip()
        lyric = html.unescape(lyric)
        if not lyric:
            continue

        for tm in tags:
            mnt = int(tm.group(1))
            sec = int(tm.group(2))
            frac = tm.group(3) or "0"
            frac_ms = int(round(float(f"0.{frac}") * 1000)) if frac != "0" else 0
            ts_ms = max(0, (mnt * 60 + sec) * 1000 + frac_ms + offset_ms)
            timed_entries.append((ts_ms, order, lyric))

    if not timed_entries:
        return []

    timed_entries.sort(key=lambda item: (item[0], item[1]))

    # Group entries with nearly identical start timestamps (<=100ms, common in bilingual LRC)
    grouped: list[tuple[int, list[str]]] = []
    for ts_ms, _order, lyric in timed_entries:
        if grouped and abs(ts_ms - grouped[-1][0]) <= 100:
            grouped[-1][1].append(lyric)
        else:
            grouped.append((ts_ms, [lyric]))

    cues: list[Cue] = []
    for idx, (start_ms, lines) in enumerate(grouped):
        if idx + 1 < len(grouped):
            next_start = grouped[idx + 1][0]
            end_ms = min(next_start, start_ms + 10000)
            if end_ms <= start_ms:
                end_ms = start_ms + 3000
        else:
            end_ms = start_ms + 4000

        # Check slash separator if single line like "日本語 / 中文" only when clearly bilingual? Keep conservative: newline / grouped lines
        text_part, trans_part = _split_bilingual_lines(lines, language_hint)
        if not text_part:
            continue

        cues.append(
            Cue(
                index=len(cues),
                start_ms=start_ms,
                end_ms=end_ms,
                text=text_part,
                translation=trans_part,
            )
        )

    return cues


def detect_language(cues: list[Cue]) -> Language:
    """Detect whether cues are Japanese ('ja') or English ('en') based on kana presence."""
    if not cues:
        return "ja"

    kana_total = 0
    cjk_total = 0
    latin_total = 0
    char_total = 0

    for cue in cues:
        sample = cue.text.strip()
        if not sample:
            continue
        char_total += sum(1 for ch in sample if not ch.isspace())
        kana_total += len(_HIRAGANA_RE.findall(sample)) + len(_KATAKANA_RE.findall(sample))
        cjk_total += len(_CJK_RE.findall(sample))
        latin_total += len(_LATIN_RE.findall(sample))

    if char_total == 0:
        return "ja"

    kana_ratio = kana_total / char_total
    if kana_ratio >= 0.02 or (kana_total > 0 and kana_total + cjk_total >= latin_total):
        return "ja"
    if latin_total > kana_total + cjk_total:
        return "en"
    return "ja" if (kana_total > 0 or cjk_total > 0) else "en"


def _sniff_format(content: str, ext: str) -> str:
    norm_ext = ext.lower().strip()
    if norm_ext in {".ass", ".ssa", ".srt", ".echo.srt", ".vtt", ".lrc"}:
        return norm_ext

    head = content[:2048]
    if "[Script Info]" in head or re.search(r"(?m)^\s*Dialogue:", head, re.IGNORECASE):
        return ".ass"
    if head.lstrip().upper().startswith("WEBVTT"):
        return ".vtt"
    if "-->" in head:
        return ".srt"
    if _LRC_TIME_TAG_RE.search(head):
        return ".lrc"
    return ".srt"


def parse_subtitle_content(
    content: str,
    ext: str = ".srt",
    language_hint: Optional[Language] = None,
) -> tuple[list[Cue], Language]:
    """Parse decoded subtitle content and return (cues, detected_language)."""
    normalized = _normalize_newlines(content.lstrip("\ufeff"))
    fmt = _sniff_format(normalized, ext)

    if fmt in {".ass", ".ssa"}:
        cues = parse_ass(normalized, language_hint=language_hint)
    elif fmt == ".vtt":
        cues = parse_vtt(normalized, language_hint=language_hint)
    elif fmt == ".lrc":
        cues = parse_lrc(normalized, language_hint=language_hint)
    else:
        cues = parse_srt(normalized, language_hint=language_hint, original_first=fmt == ".echo.srt")

    lang: Language = language_hint if language_hint in ("ja", "en") else detect_language(cues)
    return cues, lang


def parse_subtitle_file(
    path: str | Path,
    language_hint: Optional[Language] = None,
) -> tuple[list[Cue], Language]:
    """Read a subtitle file with adaptive encoding detection and parse into Cues."""
    fp = Path(path)
    raw = fp.read_bytes()
    content = decode_subtitle_bytes(raw)
    ext = ".echo.srt" if fp.name.lower().endswith(".echo.srt") else fp.suffix
    return parse_subtitle_content(content, ext=ext, language_hint=language_hint)
