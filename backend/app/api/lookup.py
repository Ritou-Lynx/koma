from __future__ import annotations

import asyncio
import json
import re
from typing import Optional

from fastapi import APIRouter, Query

from app.ai.router import ai_router, strip_think_blocks
from app.nlp.dictionary import lookup_offline
from app.nlp.phrase_heuristics import extract_heuristic_phrases
from app.nlp.tokenizer import (
    _EN_IRREGULAR_LEMMAS,
    _get_sudachi,
    analyze_word_in_context,
    deinflect_japanese,
    hiragana_to_romaji,
    katakana_to_hiragana,
)
from app.schemas import (
    CanonicalFormResponse,
    Language,
    StudyEventRequest,
    WordLookupRequest,
    WordLookupResponse,
)
from app.study.logger import study_logger

router = APIRouter(prefix="/api/lookup", tags=["lookup"])

_FAST_LOOKUP_SYSTEM = (
    "你是毫秒级影视台词词义消歧助手。只输出单行紧凑 JSON，格式严格为："
    "{\"context_meaning_zh\": \"该词在当前句中的精准中文含义\", "
    "\"context_note\": \"语境用法、语气或语法活用简注\", "
    "\"reading\": \"平假名读音(仅日语填)\", \"lemma\": \"词典原形\"}"
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _parse_fast_json(raw: str) -> dict[str, str]:
    txt = strip_think_blocks(raw).strip()
    m = _JSON_FENCE_RE.search(txt)
    if m:
        txt = m.group(1).strip()
    # Try last JSON object first in case model prefixed explanatory text
    end = txt.rfind("}")
    if end > 0:
        # Walk backwards through '{' candidates from inner/last to outer
        pos = txt.rfind("{", 0, end)
        while pos >= 0:
            try:
                obj = json.loads(txt[pos : end + 1])
                if isinstance(obj, dict) and ("context_meaning_zh" in obj or "meaning" in obj):
                    return {str(k): str(v) for k, v in obj.items() if v is not None}
            except json.JSONDecodeError:
                pass
            pos = txt.rfind("{", 0, pos)
    start = txt.find("{")
    if start >= 0 and end > start:
        try:
            obj = json.loads(txt[start : end + 1])
            if isinstance(obj, dict):
                return {str(k): str(v) for k, v in obj.items() if v is not None}
        except json.JSONDecodeError:
            pass
    return {}


@router.post("/word", response_model=WordLookupResponse)
async def lookup_word(req: WordLookupRequest) -> WordLookupResponse:
    # 1. Millisecond-level local morphological analysis + offline dictionary
    meta = analyze_word_in_context(
        cue_text=req.cue_text,
        surface=req.surface,
        char_start=req.char_start,
        char_end=req.char_end,
        language=req.language,
    )
    lemma = meta["lemma"]
    reading = meta["reading"]
    romaji_or_ipa = meta["romaji_or_ipa"]
    pos = meta["pos"]

    dict_meanings = lookup_offline(
        surface=req.surface,
        lemma=lemma,
        reading=reading,
        language=req.language,
    )

    context_meaning_zh: Optional[str] = None
    context_note: Optional[str] = None
    provider = "offline"

    # 1.5 Check persistent SQLite word_context_cache first (0 tokens, <2ms even on Stage 1!)
    cached_ctx = study_logger.get_cached_word_context(
        language=req.language,
        surface=req.surface,
        lemma=lemma,
        cue_text=req.cue_text,
    )
    if cached_ctx and cached_ctx.get("context_meaning_zh"):
        context_meaning_zh = cached_ctx["context_meaning_zh"]
        context_note = cached_ctx.get("context_note") or None
        provider = cached_ctx.get("provider") or "cache"
        if req.language == "ja" and not reading and cached_ctx.get("reading"):
            reading = katakana_to_hiragana(cached_ctx["reading"])
            romaji_or_ipa = hiragana_to_romaji(reading)
        if not dict_meanings and context_meaning_zh:
            dict_meanings = [context_meaning_zh]

    # 2. Fast contextual disambiguation via 'fast' channel when requested & not yet cached
    fast_route = ai_router.active_routes().get("fast", "heuristic")
    if (
        context_meaning_zh is None
        and req.include_context
        and fast_route != "heuristic"
        and req.cue_text.strip()
    ):
        trans_part = f"\n参考译文：{req.cue_translation}" if req.cue_translation else ""
        prompt = (
            f"语种：{'日语' if req.language == 'ja' else '英语'}\n"
            f"当前台词：{req.cue_text}{trans_part}\n"
            f"点查目标词：{req.surface}（初判原形：{lemma}，词典释义：{'; '.join(dict_meanings[:2]) or '待补充'}）\n"
            "请返回单行 JSON。"
        )
        raw_resp, used_provider = await ai_router.complete(
            dimension="fast",
            prompt=prompt,
            system_prompt=_FAST_LOOKUP_SYSTEM,
            timeout=25.0,
        )
        if used_provider != "heuristic" and raw_resp:
            parsed = _parse_fast_json(raw_resp)
            c_meaning = (parsed.get("context_meaning_zh") or parsed.get("meaning") or "").strip()
            if c_meaning:
                context_meaning_zh = c_meaning
                context_note = parsed.get("context_note", "").strip() or None
                provider = used_provider
                if req.language == "ja" and not reading and parsed.get("reading"):
                    reading = katakana_to_hiragana(parsed["reading"].strip())
                    romaji_or_ipa = hiragana_to_romaji(reading)
                if parsed.get("lemma") and lemma == req.surface:
                    lemma = parsed["lemma"].strip()
                if not dict_meanings and context_meaning_zh:
                    dict_meanings = [context_meaning_zh]
                try:
                    await asyncio.to_thread(
                        study_logger.save_cached_word_context,
                        language=req.language,
                        surface=req.surface,
                        lemma=lemma,
                        reading=reading,
                        cue_text=req.cue_text,
                        context_meaning_zh=context_meaning_zh,
                        context_note=context_note or "",
                        provider=used_provider,
                    )
                except Exception:
                    pass

    # Offline contextual supplement from local phrase heuristics if no external fast model ran
    if req.include_context and context_meaning_zh is None and req.cue_text:
        for ph in extract_heuristic_phrases(req.cue_text, language=req.language):
            if req.surface in ph.surface or ph.surface in req.surface:
                context_meaning_zh = ph.meaning_zh
                context_note = ph.note or None
                break

    # 3. Record word_lookup study event asynchronously (skip duplicate log on stage-2 context enrichment)
    if req.record_event:
        try:
            await asyncio.to_thread(
                study_logger.log_event,
                StudyEventRequest(
                    event_type="word_lookup",
                    session_id=req.session_id,
                    language=req.language,
                    surface=req.surface,
                    reading=reading,
                    meaning=context_meaning_zh or (dict_meanings[0] if dict_meanings else ""),
                    cue_text=req.cue_text,
                    payload={
                        "cue_index": req.cue_index,
                        "lemma": lemma,
                        "provider": provider,
                    },
                ),
            )
        except Exception:
            pass

    return WordLookupResponse(
        surface=req.surface,
        lemma=lemma,
        reading=reading,
        romaji_or_ipa=romaji_or_ipa,
        pos=pos,
        dict_meanings=dict_meanings,
        context_meaning_zh=context_meaning_zh,
        context_note=context_note,
        provider=provider,
    )


_JA_KANA_KANJI_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fff]")
_JA_NOTE_EXPLICIT_RE = re.compile(
    r"(?:原形|原型|辞书形|辞書形|基本形)\s*[为是：:]\s*[「『]?([^\s，,。；;（）()」』]+)[」』]?"
)
_JA_NOTE_PREFIX_RE = re.compile(
    r"(?:^|[「『（(\s：:是为])([\u3040-\u309f\u30a0-\u30ff\u4e00-\u9fffー〜～]{1,20})[」』）)]?\s*的"
    r"(?:礼貌|敬语|否定|过去|口语|谦让|连体|变形|说法|形式)"
)
_JA_ARIMASEN_RE = re.compile(r"^(.+)ありません(?:でした)?$")
_JA_GOZAIMASEN_RE = re.compile(r"^(.+)ございません(?:でした)?$")
_JA_FIXED_GREETINGS = frozenset(
    {
        "おはようございます",
        "ありがとうございます",
        "ありがとうございました",
        "すみません",
        "ごめんなさい",
        "いただきます",
        "ごちそうさまでした",
        "お疲れ様です",
        "お疲れさまです",
        "おめでとうございます",
        "いらっしゃいませ",
        "失礼します",
        "お邪魔します",
    }
)
_EN_NON_VERB_FIRST_WORDS = frozenset(
    {
        "this", "his", "its", "us", "as", "is", "yes", "thus", "plus", "less",
        "always", "perhaps", "sometimes", "towards", "besides", "across",
        "during", "morning", "evening", "nothing", "something", "everything", "anything",
    }
)


def _extract_ja_canonical_from_note(note_hint: str, surf: str) -> str:
    text = (note_hint or "").strip()
    if not text:
        return ""
    for pattern in (_JA_NOTE_EXPLICIT_RE, _JA_NOTE_PREFIX_RE):
        m = pattern.search(text)
        if not m:
            continue
        cand = m.group(1).strip("「」『』（）() ")
        if (
            cand
            and cand != surf
            and 1 <= len(cand) <= 20
            and _JA_KANA_KANJI_RE.search(cand)
        ):
            return cand
    return ""


def _is_ja_aux_tail(morph) -> bool:
    pos = morph.part_of_speech()
    if pos[0] in ("助動詞", "助詞", "接尾辞"):
        return True
    return pos[0] == "動詞" and len(pos) > 1 and pos[1] == "非自立可能"


def resolve_canonical_expression(
    surface: str,
    language: Language = "ja",
    note_hint: str = "",
) -> CanonicalFormResponse:
    surf = surface.strip()
    if not surf:
        return CanonicalFormResponse(surface=surf, canonical=surf)

    if language == "en":
        canonical = surf
        is_variant = False
        common_forms_note = ""
        words = surf.split()

        if len(words) == 1:
            meta = analyze_word_in_context(
                cue_text=surf,
                surface=surf,
                char_start=0,
                char_end=len(surf),
                language="en",
            )
            lemma = (meta.get("lemma") or "").strip()
            if lemma and lemma.lower() != surf.lower():
                canonical = lemma
                is_variant = True
                common_forms_note = f"原型：{canonical} · 剧中词形：{surf}"
        else:
            first = words[0]
            first_low = first.lower()
            first_lemma = first
            if first_low in _EN_IRREGULAR_LEMMAS and _EN_IRREGULAR_LEMMAS[first_low][1] == "verb":
                first_lemma = _EN_IRREGULAR_LEMMAS[first_low][0]
            elif first_low not in _EN_NON_VERB_FIRST_WORDS:
                meta0 = analyze_word_in_context(
                    cue_text=first,
                    surface=first,
                    char_start=0,
                    char_end=len(first),
                    language="en",
                )
                cand0 = (meta0.get("lemma") or "").strip()
                pos0 = meta0.get("pos") or ""
                if (
                    cand0
                    and cand0.lower() != first_low
                    and (first_low.endswith(("ed", "ies", "ing")) or "verb" in pos0)
                ):
                    first_lemma = cand0

            if first_lemma.lower() != first_low:
                canonical = " ".join([first_lemma] + words[1:])
                is_variant = True
                common_forms_note = f"原型：{canonical} · 剧中形式：{surf}"

        dict_meanings = lookup_offline(
            surface=surf,
            lemma=canonical,
            reading="",
            language="en",
        )[:3]
        return CanonicalFormResponse(
            surface=surf,
            canonical=canonical,
            canonical_reading="",
            surface_reading="",
            is_variant=is_variant,
            common_forms_note=common_forms_note,
            dict_meanings=dict_meanings,
        )

    # Japanese resolution
    surface_reading = study_logger._enrich_ja_phonetics(surf, "")[0]
    canonical = surf

    hint_cand = _extract_ja_canonical_from_note(note_hint, surf)
    if hint_cand:
        canonical = hint_cand
    elif surf not in _JA_FIXED_GREETINGS:
        m_ari = _JA_ARIMASEN_RE.match(surf)
        m_goz = _JA_GOZAIMASEN_RE.match(surf)
        if m_ari:
            canonical = f"{m_ari.group(1)}ない"
        elif m_goz:
            stem = m_goz.group(1)
            if stem.endswith(("う", "く", "ぐ", "す", "つ")):
                sudachi_tok, sudachi_mode = _get_sudachi()
                if sudachi_tok is not None and sudachi_mode is not None:
                    try:
                        morphs = list(sudachi_tok.tokenize(surf, sudachi_mode))
                        if morphs and morphs[0].part_of_speech()[0] == "形容詞" and stem.endswith("う"):
                            canonical = morphs[0].dictionary_form() or f"{stem}ない"
                        else:
                            canonical = f"{stem}ない"
                    except Exception:
                        canonical = f"{stem}ない"
                else:
                    canonical = f"{stem}ない"
            else:
                canonical = f"{stem}ない"
        else:
            sudachi_tok, sudachi_mode = _get_sudachi()
            if sudachi_tok is not None and sudachi_mode is not None:
                try:
                    morphs = list(sudachi_tok.tokenize(surf, sudachi_mode))
                    if morphs:
                        pos0 = morphs[0].part_of_speech()
                        if pos0[0] in ("動詞", "形容詞", "形状詞") and all(
                            _is_ja_aux_tail(m) for m in morphs[1:]
                        ):
                            cand = morphs[0].dictionary_form() or surf
                            if (
                                pos0[0] == "動詞"
                                and cand.endswith(("かす", "がす", "たす", "なす", "ばす", "ます", "らす", "わす"))
                            ):
                                deinf_cand, _ = deinflect_japanese(surf)
                                if deinf_cand != cand and deinf_cand != surf:
                                    cand_m = sudachi_tok.tokenize(deinf_cand, sudachi_mode)
                                    if (
                                        len(cand_m) == 1
                                        and cand_m[0].part_of_speech()[0] == "動詞"
                                        and cand_m[0].dictionary_form() == deinf_cand
                                    ):
                                        cand = deinf_cand
                            canonical = cand
                        elif (
                            len(morphs) >= 2
                            and pos0[0] == "名詞"
                            and "サ変可能" in pos0
                            and morphs[1].dictionary_form() == "する"
                            and all(_is_ja_aux_tail(m) for m in morphs[2:])
                        ):
                            canonical = f"{morphs[0].surface()}する"
                except Exception:
                    pass
            else:
                deinf_cand, _ = deinflect_japanese(surf)
                if deinf_cand:
                    canonical = deinf_cand

    canonical_reading = study_logger._enrich_ja_phonetics(canonical, "")[0]
    is_variant = canonical != surf
    common_forms_note = ""
    if is_variant:
        if (
            canonical.endswith("ない")
            and len(canonical) > 2
            and surf.endswith(("ありません", "ありませんでした", "ございません", "ございませんでした"))
            and not canonical[:-2].endswith(("く", "は", "も", "で"))
        ):
            common_forms_note = (
                f"常见形式：{canonical}（原形）· {canonical[:-2]}のない（连体）· {surf}（敬语）"
            )
        else:
            read_part = f"（{canonical_reading}）" if canonical_reading else ""
            common_forms_note = f"原型：{canonical}{read_part} · 剧中变形：{surf}"

    dict_meanings = lookup_offline(
        surface=surf,
        lemma=canonical,
        reading=canonical_reading,
        language="ja",
    )[:3]

    return CanonicalFormResponse(
        surface=surf,
        canonical=canonical,
        canonical_reading=canonical_reading,
        surface_reading=surface_reading,
        is_variant=is_variant,
        common_forms_note=common_forms_note,
        dict_meanings=dict_meanings,
    )


@router.get("/canonical", response_model=CanonicalFormResponse)
async def get_canonical_form(
    surface: str = Query(..., min_length=1),
    lang: Language = Query(default="ja"),
    note: str = Query(default=""),
) -> CanonicalFormResponse:
    return resolve_canonical_expression(surface=surface, language=lang, note_hint=note)
