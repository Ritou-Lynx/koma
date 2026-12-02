from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Callable, Optional

from app.ai.router import ai_router, strip_think_blocks
from app.cache.manager import compute_line_hash as cache_line_hash
from app.nlp.phrase_heuristics import extract_heuristic_phrases
from app.nlp.tokenizer import (
    has_kanji,
    katakana_to_hiragana,
    populate_cues_tokens,
    split_kanji_okurigana,
    tokenize_text,
)
from app.schemas import Cue, EchoCacheV1, Language, PhraseChunk, RubyToken, SurgicalOp

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)

_BATCH_SYSTEM_PROMPT = (
    "你是 Echo 视频精读工作台的日/英字幕语法与短语校准引擎。"
    "请结合跨句语境，严格以精简 JSON Diff 格式输出（不要输出任何 Markdown 解释文字）：\n"
    "1) reading_fixes：仅列出初稿中读错的多音字/同形异读词（无错则为空数组），"
    "格式为 {\"surface\": \"原词\", \"wrong_reading\": \"旧假名\", \"right_reading\": \"正确平假名\"}；\n"
    "2) phrases：以语法准确性为前提，每句提取 0～3 个可跨句复用的惯用词组、固定搭配或复合语法结构（surface 必须与原句字符完全一致）：\n"
    "   - 边界准则：将专有名词、普通主宾语名词与谓语/句尾语法结构分离，不要把整句或半句话粘成一个大块，也不要把复合语法切得过碎；若句中无值得单独标注的短语或复合语法，返回空数组 []；\n"
    "   - 格式为 {\"surface\": \"原句连续子串\", \"char_start\": 起始索引, \"char_end\": 结束索引, "
    "\"reading\": \"平假名读音(英语留空)\", \"meaning_zh\": \"该词组/语法结构在句中的精准释义\", \"note\": \"简明语法构成或用法说明\"}。"
)


def _extract_json_payload(raw_text: str) -> Any:
    """Robustly parse JSON object or array from LLM output."""
    text = strip_think_blocks(raw_text).strip()
    if not text:
        return None

    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Locate outermost JSON object or array
    obj_start = text.find("{")
    arr_start = text.find("[")
    starts = [pos for pos in (obj_start, arr_start) if pos >= 0]
    if not starts:
        return None
    first = min(starts)
    closing = "}" if text[first] == "{" else "]"
    last = text.rfind(closing)
    if last > first:
        try:
            return json.loads(text[first : last + 1])
        except json.JSONDecodeError:
            return None
    return None


def _reading_for_ja_surface(surface: str) -> str:
    toks = tokenize_text(surface, language="ja")
    return "".join(t.reading if t.reading else katakana_to_hiragana(t.surface) for t in toks)


def apply_reading_fixes(
    cue_text: str,
    tokens: list[RubyToken],
    reading_fixes: list[dict[str, Any]],
    language: Language = "ja",
) -> list[RubyToken]:
    """
    Apply LLM polyphone reading fixes onto RubyTokens while strictly preserving
    "".join(t.surface for t in tokens) == cue_text and non-kanji reading == "".
    """
    if not tokens or "".join(t.surface for t in tokens) != cue_text:
        base_tokens = tokenize_text(cue_text, language=language)
    else:
        base_tokens = [RubyToken(surface=t.surface, reading=t.reading) for t in tokens]

    if language != "ja" or not reading_fixes:
        return base_tokens

    current = base_tokens
    for fix in reading_fixes:
        if not isinstance(fix, dict):
            continue
        surf = str(fix.get("surface") or "").strip()
        right_raw = str(
            fix.get("right_reading") or fix.get("reading") or ""
        ).strip()
        wrong_raw = str(fix.get("wrong_reading") or "").strip()
        right_hira = katakana_to_hiragana(right_raw)
        wrong_hira = katakana_to_hiragana(wrong_raw)

        if not surf or not right_hira or not has_kanji(surf) or has_kanji(right_hira):
            continue

        replacement_tokens = split_kanji_okurigana(surf, right_hira)

        # Pass 1: exact single-token or multi-token boundary match
        updated: list[RubyToken] = []
        i = 0
        n = len(current)
        replaced_any = False
        while i < n:
            matched_span = 0
            acc_surf = ""
            acc_read_parts: list[str] = []
            for j in range(i, n):
                acc_surf += current[j].surface
                acc_read_parts.append(
                    current[j].reading
                    if current[j].reading
                    else katakana_to_hiragana(current[j].surface)
                )
                if acc_surf == surf:
                    joined_read = "".join(acc_read_parts)
                    if not wrong_hira or joined_read == wrong_hira or current[i].reading == wrong_hira:
                        matched_span = j - i + 1
                    break
                if not surf.startswith(acc_surf):
                    break

            if matched_span > 0:
                updated.extend(
                    RubyToken(surface=rt.surface, reading=rt.reading)
                    for rt in replacement_tokens
                )
                i += matched_span
                replaced_any = True
            else:
                updated.append(current[i])
                i += 1

        # Pass 2: exact character-offset splice across arbitrary token boundaries (e.g. surf="入って" spanning "入" + "っては")
        if not replaced_any and surf in cue_text:
            pos = cue_text.find(surf)
            while pos >= 0:
                span_start = pos
                span_end = pos + len(surf)
                spliced: list[RubyToken] = []
                cur = 0
                inserted = False
                for tok in current:
                    t_start = cur
                    t_end = cur + len(tok.surface)
                    cur = t_end
                    if t_end <= span_start or t_start >= span_end:
                        spliced.append(tok)
                        continue
                    if t_start < span_start:
                        prefix_s = tok.surface[: span_start - t_start]
                        spliced.extend(tokenize_text(prefix_s, language="ja"))
                    if not inserted:
                        spliced.extend(
                            RubyToken(surface=rt.surface, reading=rt.reading)
                            for rt in replacement_tokens
                        )
                        inserted = True
                    if t_end > span_end:
                        suffix_s = tok.surface[span_end - t_start :]
                        spliced.extend(tokenize_text(suffix_s, language="ja"))
                if "".join(t.surface for t in spliced) == cue_text:
                    updated = spliced
                    current = spliced
                pos = cue_text.find(surf, span_end)

        if "".join(t.surface for t in updated) == cue_text:
            current = updated

    # Final invariant enforcement
    final_tokens: list[RubyToken] = []
    for t in current:
        if not t.surface:
            continue
        if not has_kanji(t.surface):
            final_tokens.append(RubyToken(surface=t.surface, reading=""))
        else:
            final_tokens.append(
                RubyToken(surface=t.surface, reading=katakana_to_hiragana(t.reading))
            )

    if "".join(t.surface for t in final_tokens) != cue_text:
        return tokenize_text(cue_text, language=language)
    return final_tokens


def align_and_validate_phrases(
    cue_text: str,
    raw_phrases: list[dict[str, Any]],
    language: Language = "ja",
) -> list[PhraseChunk]:
    """
    Validate and realign PhraseChunks against cue_text:
    - Ensures 0 <= char_start < char_end <= len(cue_text) and cue_text[char_start:char_end] == surface.
    - Auto-locates shifted or missing indices via closest match in cue_text.
    - Safely discards hallucinated phrases not present in cue_text.
    - Removes overlapping intervals and sorts by char_start ascending.
    """
    if not cue_text or not raw_phrases:
        return []

    validated: list[PhraseChunk] = []
    text_len = len(cue_text)

    for raw in raw_phrases:
        if not isinstance(raw, dict):
            continue
        surf = str(raw.get("surface") or "").strip()
        meaning_zh = str(raw.get("meaning_zh") or raw.get("meaning") or "").strip()
        note = str(raw.get("note") or "").strip()
        reading_raw = str(raw.get("reading") or "").strip()

        if not surf or not meaning_zh:
            continue

        cs_raw = raw.get("char_start")
        ce_raw = raw.get("char_end")
        cs: Optional[int] = cs_raw if isinstance(cs_raw, int) else None
        ce: Optional[int] = ce_raw if isinstance(ce_raw, int) else None

        if cs is not None and ce is not None and 0 <= cs < ce <= text_len and cue_text[cs:ce] == surf:
            aligned_start, aligned_end = cs, ce
        else:
            # Find all exact occurrences of surf in cue_text
            occurrences: list[int] = []
            search_from = 0
            while True:
                found = cue_text.find(surf, search_from)
                if found < 0:
                    break
                occurrences.append(found)
                search_from = found + 1

            if not occurrences:
                # Hallucinated or mutated substring: safely discard
                continue

            if cs is not None:
                best_start = min(occurrences, key=lambda pos: abs(pos - cs))
            else:
                best_start = occurrences[0]
            aligned_start = best_start
            aligned_end = best_start + len(surf)

        if language == "ja":
            reading = katakana_to_hiragana(reading_raw) if reading_raw else _reading_for_ja_surface(surf)
        else:
            reading = ""

        validated.append(
            PhraseChunk(
                surface=surf,
                char_start=aligned_start,
                char_end=aligned_end,
                reading=reading,
                meaning_zh=meaning_zh,
                note=note,
            )
        )

    # Deduplicate & prevent overlapping spans (prefer longer spans when overlapping, then earlier start)
    validated.sort(key=lambda p: (-(p.char_end - p.char_start), p.char_start))
    non_overlapping: list[PhraseChunk] = []
    for cand in validated:
        if any(
            not (cand.char_end <= kept.char_start or cand.char_start >= kept.char_end)
            for kept in non_overlapping
        ):
            continue
        non_overlapping.append(cand)

    non_overlapping.sort(key=lambda p: p.char_start)
    return non_overlapping


def apply_diff_to_cue(
    cue: Cue,
    diff_item: dict[str, Any],
    language: Language = "ja",
    replace_existing_phrases: bool = False,
) -> Cue:
    """Apply a single cue Diff object ({reading_fixes, phrases}) onto a Cue safely."""
    reading_fixes = diff_item.get("reading_fixes")
    if not isinstance(reading_fixes, list):
        reading_fixes = []

    cue.tokens = apply_reading_fixes(
        cue_text=cue.text,
        tokens=cue.tokens,
        reading_fixes=reading_fixes,
        language=language,
    )

    if "phrases" in diff_item and isinstance(diff_item["phrases"], list):
        aligned = align_and_validate_phrases(
            cue_text=cue.text,
            raw_phrases=diff_item["phrases"],
            language=language,
        )
        if aligned or replace_existing_phrases:
            cue.phrases = aligned
        elif not cue.phrases:
            cue.phrases = extract_heuristic_phrases(cue.text, language=language)

    cue.line_hash = cache_line_hash(language, cue.text)
    return cue


def _format_cue_draft_for_prompt(cue: Cue) -> str:
    ruby_draft = ", ".join(
        f"{t.surface}[{t.reading}]" for t in cue.tokens if t.reading
    )
    parts = [f"[{cue.index}] {cue.text}"]
    if cue.translation:
        parts.append(f"译: {cue.translation}")
    if ruby_draft:
        parts.append(f"初稿注音: {ruby_draft}")
    return " | ".join(parts)


def _build_batch_prompt(cues: list[Cue], language: Language) -> str:
    lang_label = "日语" if language == "ja" else "英语"
    lines = [
        f"语言：{lang_label}。以下共 {len(cues)} 句连续视频台词。",
        "请只返回 JSON 对象：{\"items\": [{\"index\": 句号, \"reading_fixes\": [...], \"phrases\": [...]}]}。",
        "若某句既无读音错误也无值得提取的短语块，可省略该句以节省输出。",
        "",
    ]
    for c in cues:
        lines.append(_format_cue_draft_for_prompt(c))
    return "\n".join(lines)


def _parse_diff_map(raw_output: str) -> dict[int, dict[str, Any]]:
    payload = _extract_json_payload(raw_output)
    items: list[Any] = []
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        items = payload["items"]
    elif isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict) and ("reading_fixes" in payload or "phrases" in payload):
        idx = payload.get("index", 0)
        if isinstance(idx, int):
            return {idx: payload}

    mapping: dict[int, dict[str, Any]] = {}
    for entry in items:
        if isinstance(entry, dict) and isinstance(entry.get("index"), int):
            mapping[entry["index"]] = entry
    return mapping


async def calibrate_cache(
    cache: EchoCacheV1,
    batch_size: int = 60,
    force: bool = False,
) -> tuple[EchoCacheV1, int, str]:
    """
    Batch-calibrate an EchoCacheV1 in 50-80 cue chunks using Diff mode.
    Returns (updated_cache, updated_cues_count, provider_used).
    """
    language = cache.language
    populate_cues_tokens(cache.cues, language=language)

    already_calibrated = any(
        marker in (cache.generated_by or "")
        for marker in ("calibrated", "prebake")
    )

    target_cues: list[Cue] = []
    for cue in cache.cues:
        if not cue.text.strip():
            continue
        expected_hash = cache_line_hash(language, cue.text)
        needs_update = (
            force
            or not already_calibrated
            or cue.line_hash != expected_hash
            or not cue.tokens
        )
        if needs_update:
            target_cues.append(cue)

    if not target_cues:
        active = ai_router.active_routes().get("batch", "cache")
        return cache, 0, active

    clamped_batch = max(1, min(batch_size, 80))
    routes = ai_router.active_routes()
    if routes.get("batch") == "heuristic":
        updated_count = 0
        for cue in target_cues:
            cue.tokens = tokenize_text(cue.text, language=language)
            cue.phrases = extract_heuristic_phrases(cue.text, language=language)
            cue.line_hash = cache_line_hash(language, cue.text)
            updated_count += 1
        return cache, updated_count, "heuristic"

    used_provider = "heuristic"
    updated_count = 0

    for start in range(0, len(target_cues), clamped_batch):
        batch = target_cues[start : start + clamped_batch]
        prompt = _build_batch_prompt(batch, language=language)
        raw_resp, provider = await ai_router.complete(
            dimension="batch",
            prompt=prompt,
            system_prompt=_BATCH_SYSTEM_PROMPT,
            timeout=120.0,
        )

        if provider != "heuristic" and raw_resp:
            used_provider = provider
            diff_map = _parse_diff_map(raw_resp)
            for cue in batch:
                if cue.index in diff_map:
                    apply_diff_to_cue(cue, diff_map[cue.index], language=language)
                else:
                    cue.line_hash = cache_line_hash(language, cue.text)
                updated_count += 1
        else:
            for cue in batch:
                if not cue.phrases:
                    cue.phrases = extract_heuristic_phrases(cue.text, language=language)
                cue.line_hash = cache_line_hash(language, cue.text)
                updated_count += 1

    if used_provider != "heuristic":
        cache.generated_by = f"echo-calibrated:{used_provider}"

    return cache, updated_count, used_provider


# Alias for external callers
enrich_cache = calibrate_cache

_TRANSLATE_SYSTEM_PROMPT = (
    "你是影视外语精读字幕翻译引擎。请结合连续台词的剧情与说话人语气，"
    "将每句外语台词翻译为自然、准确、口语化的简体中文。\n"
    "严格只返回 JSON 对象：{\"items\": [{\"index\": 句号整数, \"zh\": \"中文译文\"}]}，禁止输出任何解释文字。"
)


def _parse_translation_map(raw_output: str) -> dict[int, str]:
    payload = _extract_json_payload(raw_output)
    items: list[Any] = []
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        items = payload["items"]
    elif isinstance(payload, list):
        items = payload

    out: dict[int, str] = {}
    for entry in items:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        zh = str(entry.get("zh") or entry.get("translation") or "").strip()
        if isinstance(idx, int) and zh:
            out[idx] = zh
    return out


async def translate_missing_cues(
    cache: EchoCacheV1,
    batch_size: int = 50,
    force: bool = False,
    on_batch_done: Optional[Callable[[EchoCacheV1], None]] = None,
) -> tuple[EchoCacheV1, int, str]:
    """
    Concurrently batch-translate cues that lack Chinese translation (4x parallel batches, progressive disk save).
    Returns (updated_cache, translated_count, provider_used).
    """
    language = cache.language
    lang_label = "日语" if language == "ja" else "英语"
    targets = [
        c
        for c in cache.cues
        if c.text.strip() and (force or not (c.translation or "").strip())
    ]
    if not targets:
        return cache, 0, "cache"

    clamped_batch = max(1, min(batch_size, 60))
    batches = [
        targets[start : start + clamped_batch]
        for start in range(0, len(targets), clamped_batch)
    ]

    sem = asyncio.Semaphore(4)
    used_provider = "heuristic"
    translated_count = 0

    async def _run_batch(batch: list[Cue]) -> None:
        nonlocal used_provider, translated_count
        async with sem:
            lines = [
                f"源语言：{lang_label}。请将以下 {len(batch)} 句连续台词逐句译为简体中文（严格保留句号 index）：",
                "",
            ]
            for c in batch:
                lines.append(f"[{c.index}] {c.text}")
            prompt = "\n".join(lines)

            raw_resp, provider = await ai_router.complete(
                dimension="fast",
                prompt=prompt,
                system_prompt=_TRANSLATE_SYSTEM_PROMPT,
                timeout=60.0,
            )
            if provider == "heuristic" or not raw_resp:
                raw_resp, provider = await ai_router.complete(
                    dimension="batch",
                    prompt=prompt,
                    system_prompt=_TRANSLATE_SYSTEM_PROMPT,
                    timeout=90.0,
                )

            if provider != "heuristic" and raw_resp:
                used_provider = provider
                t_map = _parse_translation_map(raw_resp)
                batch_hits = 0
                for c in batch:
                    if c.index in t_map:
                        c.translation = t_map[c.index]
                        batch_hits += 1
                if batch_hits > 0:
                    translated_count += batch_hits
                    if on_batch_done is not None:
                        try:
                            on_batch_done(cache)
                        except Exception:
                            pass

    await asyncio.gather(*(_run_batch(b) for b in batches))
    return cache, translated_count, used_provider


def _resolve_cue_pos(cues: list[Cue], target_index: int) -> int:
    if not cues:
        raise ValueError("cues list is empty")
    if 0 <= target_index < len(cues) and cues[target_index].index == target_index:
        return target_index
    for idx, c in enumerate(cues):
        if c.index == target_index:
            return idx
    if 0 <= target_index < len(cues):
        return target_index
    raise IndexError(f"Cue index {target_index} not found")


async def recompute_single_cue(
    cues: list[Cue],
    target_index: int,
    language: Language = "ja",
    instruction: str = "",
    discussion: Optional[list[dict[str, str]]] = None,
) -> tuple[Cue, str]:
    """
    Recompute a single cue's RubyTokens and PhraseChunks on-demand using
    +/- 3 surrounding cues for narrative context (plus optional user instruction /
    AI chat discussion conclusions), updating line_hash.
    Returns (updated_cue, used_provider).
    """
    pos = _resolve_cue_pos(cues, target_index)
    target_cue = cues[pos]
    if not target_cue.tokens or "".join(t.surface for t in target_cue.tokens) != target_cue.text:
        target_cue.tokens = tokenize_text(target_cue.text, language=language)
    target_cue.line_hash = cache_line_hash(language, target_cue.text)

    win_start = max(0, pos - 3)
    win_end = min(len(cues), pos + 4)
    window = cues[win_start:win_end]

    context_lines: list[str] = []
    for c in window:
        marker = ">>> " if c is target_cue else "    "
        trans = f" | 译: {c.translation}" if c.translation else ""
        context_lines.append(f"{marker}[{c.index}] {c.text}{trans}")

    ruby_draft = ", ".join(
        f"{t.surface}[{t.reading}]" for t in target_cue.tokens if t.reading
    )
    extra_sections: list[str] = []
    if discussion:
        disc_lines = [
            f"{'用户' if m.get('role') == 'user' else 'AI'}：{m.get('text', '')}"
            for m in discussion[-6:]
            if m.get("text")
        ]
        if disc_lines:
            extra_sections.append(
                "【参考刚才关于本句的对错讨论结论（请严格据此修正读音与短语块）】\n"
                + "\n".join(disc_lines)
            )
    if instruction and instruction.strip():
        extra_sections.append(f"【用户明确修正指令】{instruction.strip()}")

    extra_block = ("\n\n" + "\n\n".join(extra_sections)) if extra_sections else ""

    prompt = (
        f"语言：{'日语' if language == 'ja' else '英语'}\n"
        "以下为前后各 3 句剧情语境（`>>>` 标记需要重新校准的目标句）：\n"
        + "\n".join(context_lines)
        + f"\n\n目标句初稿注音：{ruby_draft or '无汉字注音'}"
        + extra_block
        + f"\n\n请仅针对目标句 [{target_cue.index}] 输出 JSON Diff："
        f"{{\"index\": {target_cue.index}, \"reading_fixes\": [...], \"phrases\": [...]}}"
    )

    raw_resp, provider = await ai_router.complete(
        dimension="batch",
        prompt=prompt,
        system_prompt=_BATCH_SYSTEM_PROMPT,
        timeout=60.0,
    )

    if provider != "heuristic" and raw_resp:
        diff_map = _parse_diff_map(raw_resp)
        diff_item = diff_map.get(target_cue.index)
        if diff_item is None and diff_map:
            diff_item = next(iter(diff_map.values()))
        if diff_item is not None:
            apply_diff_to_cue(
                target_cue,
                diff_item,
                language=language,
                replace_existing_phrases=True,
            )
            return target_cue, provider

    # Heuristic fallback
    target_cue.phrases = extract_heuristic_phrases(target_cue.text, language=language)
    target_cue.line_hash = cache_line_hash(language, target_cue.text)
    return target_cue, "heuristic"


_SURGICAL_PATCH_SYSTEM_PROMPT = (
    "你是 Echo 视频外语精读工作台的【微创字幕补丁生成器】。\n"
    "你的任务是根据用户与 AI 的讨论历史或明确修改指令，只针对当前这一句台词生成最小化的局部修改提案（JSON），供用户勾选确认后应用。\n"
    "必须严格遵守以下两条铁律：\n"
    "1. 【用户意图最高优先级】：对话历史中，用户（`用户`）可能正在反驳、追问或纠正 AI（`AI`）前几轮不够准确或不理想的回答。请全局分析整段对话，严格以用户的纠正方向、关注焦点与最终意图为准；若 AI 前序建议被用户否定，绝不可采纳！\n"
    "2. 【微创冻结原则（严禁误伤未提及部分）】：只输出对话或指令中明确涉及的那几个局部修改项！句中未被讨论到的其他词的读音、分词切分、其他重点短语或译文，一律禁止改动（保持空数组或 null）。\n\n"
    "请严格只返回一个 JSON 对象（不要输出任何 Markdown 解释文字）：\n"
    "{\n"
    "  \"token_edits\": [\n"
    "    {\"target_substring\": \"原句精确连续子串(如 あげて 或 明日)\", \"tokens\": [{\"surface\": \"あげて\", \"reading\": \"\"}]}\n"
    "  ],\n"
    "  \"phrase_upserts\": [\n"
    "    {\"surface\": \"原句连续子串\", \"reading\": \"平假名(英语留空)\", \"meaning_zh\": \"精准释义\", \"note\": \"用法说明\"}\n"
    "  ],\n"
    "  \"phrase_removals\": [\"要取消划线的短语surface\"],\n"
    "  \"translation\": \"仅当对话明确要求或讨论了修改整句中文翻译时才填写新译文，否则填 null\"\n"
    "}"
)


def _format_token_span(toks: list[RubyToken]) -> str:
    return " · ".join(
        f"{t.surface}({t.reading})" if t.reading else t.surface
        for t in toks
    )


def _locate_token_edit_span(
    cue_text: str,
    target_substring: str,
    token_spans: list[tuple[int, int, RubyToken]],
) -> Optional[tuple[int, int]]:
    """Find [char_start, char_end) for target_substring, preferring exact token boundaries."""
    if not target_substring or target_substring not in cue_text:
        return None

    starts = {ts for ts, _te, _tok in token_spans}
    ends = {te for _ts, te, _tok in token_spans}

    occurrences: list[int] = []
    pos = cue_text.find(target_substring)
    while pos >= 0:
        occurrences.append(pos)
        pos = cue_text.find(target_substring, pos + 1)

    for occ in occurrences:
        end = occ + len(target_substring)
        if occ in starts and end in ends:
            return occ, end

    first = occurrences[0]
    return first, first + len(target_substring)


async def propose_surgical_cue_patch(
    cues: list[Cue],
    target_index: int,
    language: Language,
    discussion: list[dict[str, str]],
    instruction: str = "",
) -> tuple[list[SurgicalOp], str]:
    """
    Propose minimal, reviewable SurgicalOps derived from user-AI discussion
    and/or an explicit instruction without mutating unrelated tokens/phrases.
    Returns (ops, used_provider).
    """
    pos = _resolve_cue_pos(cues, target_index)
    target_cue = cues[pos]
    if not target_cue.tokens or "".join(t.surface for t in target_cue.tokens) != target_cue.text:
        target_cue.tokens = tokenize_text(target_cue.text, language=language)

    token_spans: list[tuple[int, int, RubyToken]] = []
    cursor = 0
    token_state_parts: list[str] = []
    for tok in target_cue.tokens:
        t_start = cursor
        t_end = cursor + len(tok.surface)
        token_spans.append((t_start, t_end, tok))
        r_str = f"({tok.reading})" if tok.reading else ""
        token_state_parts.append(f"[{t_start}..{t_end}] {tok.surface}{r_str}")
        cursor = t_end

    phrase_state_parts = [
        f"- {p.surface} [{p.char_start}..{p.char_end}]: {p.meaning_zh}"
        + (f" | {p.note}" if p.note else "")
        for p in target_cue.phrases
    ]

    win_start = max(0, pos - 2)
    win_end = min(len(cues), pos + 3)
    ctx_lines = [
        f"{'>>> ' if c is target_cue else '    '}[{c.index}] {c.text}"
        + (f" | 译: {c.translation}" if c.translation else "")
        for c in cues[win_start:win_end]
    ]

    sections: list[str] = [
        f"语言：{'日语' if language == 'ja' else '英语'}",
        "【上下文参考】\n" + "\n".join(ctx_lines),
        (
            "【目标句当前完整状态（未提及部分必须保持冻结）】\n"
            f"原文 (text): {target_cue.text}\n"
            f"当前译文 (translation): {target_cue.translation or '（空）'}\n"
            f"当前分词与注音 (tokens): {', '.join(token_state_parts) or '（无）'}\n"
            "当前重点短语 (phrases):\n"
            + ("\n".join(phrase_state_parts) if phrase_state_parts else "（无）")
        ),
    ]

    if discussion:
        disc_lines: list[str] = []
        for msg in discussion[-10:]:
            role = msg.get("role") if isinstance(msg, dict) else getattr(msg, "role", "user")
            text_val = msg.get("text", "") if isinstance(msg, dict) else getattr(msg, "text", "")
            if str(text_val).strip():
                disc_lines.append(f"{'用户' if role == 'user' else 'AI'}：{str(text_val).strip()}")
        if disc_lines:
            sections.append("【本句讨论历史（以用户最终纠正意图为准）】\n" + "\n".join(disc_lines))

    if instruction and instruction.strip():
        sections.append(f"【用户明确指令】\n{instruction.strip()}")

    prompt = "\n\n".join(sections)

    raw_resp, provider = await ai_router.complete(
        dimension="ask",
        prompt=prompt,
        system_prompt=_SURGICAL_PATCH_SYSTEM_PROMPT,
        timeout=60.0,
    )

    if provider == "heuristic" or not raw_resp:
        return [], provider

    payload = _extract_json_payload(raw_resp)
    if not isinstance(payload, dict):
        return [], provider

    ops: list[SurgicalOp] = []

    # 1. token_edits
    raw_token_edits = payload.get("token_edits")
    if isinstance(raw_token_edits, list):
        for item in raw_token_edits:
            if not isinstance(item, dict):
                continue
            target_sub = str(item.get("target_substring") or "")
            if target_sub and target_sub not in target_cue.text:
                target_sub = target_sub.strip()
            raw_toks = item.get("tokens")
            if not target_sub or not isinstance(raw_toks, list) or not raw_toks:
                continue

            rep_tokens: list[RubyToken] = []
            for rt in raw_toks:
                if not isinstance(rt, dict):
                    continue
                surf = str(rt.get("surface") or "")
                if not surf:
                    continue
                raw_read = str(rt.get("reading") or "").strip()
                if language == "ja" and has_kanji(surf):
                    read = katakana_to_hiragana(raw_read)
                else:
                    read = ""
                rep_tokens.append(RubyToken(surface=surf, reading=read))

            if "".join(t.surface for t in rep_tokens) != target_sub:
                continue

            span = _locate_token_edit_span(target_cue.text, target_sub, token_spans)
            if span is None:
                continue
            cs, ce = span

            overlapping = [
                (ts, te, tok)
                for ts, te, tok in token_spans
                if not (te <= cs or ts >= ce)
            ]
            if not overlapping:
                continue

            # Expand to exact token boundaries if substring split inside an existing token
            bound_start = overlapping[0][0]
            bound_end = overlapping[-1][1]
            if bound_start < cs or bound_end > ce:
                prefix_toks = (
                    tokenize_text(target_cue.text[bound_start:cs], language=language)
                    if bound_start < cs
                    else []
                )
                suffix_toks = (
                    tokenize_text(target_cue.text[ce:bound_end], language=language)
                    if ce < bound_end
                    else []
                )
                rep_tokens = [*prefix_toks, *rep_tokens, *suffix_toks]
                cs, ce = bound_start, bound_end

            before_toks = [tok for _ts, _te, tok in overlapping]
            before_str = _format_token_span(before_toks)
            after_str = _format_token_span(rep_tokens)
            if before_str == after_str:
                continue

            ops.append(
                SurgicalOp(
                    op_id=f"op-{len(ops) + 1}",
                    kind="token_span",
                    label=f"词元/注音：{target_cue.text[cs:ce]}",
                    before=before_str,
                    after=after_str,
                    char_start=cs,
                    char_end=ce,
                    replacement_tokens=rep_tokens,
                )
            )

    # 2. phrase_upserts
    raw_upserts = payload.get("phrase_upserts")
    if isinstance(raw_upserts, list):
        for item in raw_upserts:
            if not isinstance(item, dict):
                continue
            validated = align_and_validate_phrases(target_cue.text, [item], language=language)
            for p in validated:
                existing = next(
                    (ep for ep in target_cue.phrases if ep.surface == p.surface),
                    None,
                )
                if (
                    existing is not None
                    and existing.char_start == p.char_start
                    and existing.char_end == p.char_end
                    and existing.reading == p.reading
                    and existing.meaning_zh == p.meaning_zh
                    and existing.note == p.note
                ):
                    continue
                before_str = (
                    f"{existing.surface}：{existing.meaning_zh}"
                    if existing is not None
                    else "（新增短语）"
                )
                ops.append(
                    SurgicalOp(
                        op_id=f"op-{len(ops) + 1}",
                        kind="phrase_upsert",
                        label=f"重点短语：{p.surface}（{p.meaning_zh}）",
                        before=before_str,
                        after=f"{p.surface}：{p.meaning_zh}",
                        char_start=p.char_start,
                        char_end=p.char_end,
                        phrase=p,
                    )
                )

    # 3. phrase_removals
    raw_removals = payload.get("phrase_removals")
    if isinstance(raw_removals, list):
        for raw_surf in raw_removals:
            surf = str(raw_surf or "").strip()
            if not surf:
                continue
            existing = next(
                (ep for ep in target_cue.phrases if ep.surface == surf),
                None,
            )
            if existing is None:
                continue
            ops.append(
                SurgicalOp(
                    op_id=f"op-{len(ops) + 1}",
                    kind="phrase_remove",
                    label=f"移除短语：{surf}",
                    before=surf,
                    after="（移除）",
                    char_start=existing.char_start,
                    char_end=existing.char_end,
                    remove_surface=surf,
                )
            )

    # 4. translation
    raw_trans = payload.get("translation")
    if isinstance(raw_trans, str):
        clean_trans = raw_trans.strip()
        if (
            clean_trans
            and clean_trans.lower() != "null"
            and clean_trans != (target_cue.translation or "").strip()
        ):
            ops.append(
                SurgicalOp(
                    op_id=f"op-{len(ops) + 1}",
                    kind="translation",
                    label=f"修改译文：{clean_trans}",
                    before=target_cue.translation or "（空）",
                    after=clean_trans,
                    translation=clean_trans,
                )
            )

    return ops, provider
