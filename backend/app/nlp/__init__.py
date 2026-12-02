from __future__ import annotations

from app.nlp.dictionary import lookup_offline
from app.nlp.phrase_heuristics import extract_heuristic_phrases, extract_phrases
from app.nlp.tokenizer import (
    analyze_word_in_context,
    hiragana_to_romaji,
    katakana_to_hiragana,
    populate_cues_tokens,
    split_kanji_okurigana,
    tokenize_text,
)

__all__ = [
    "katakana_to_hiragana",
    "hiragana_to_romaji",
    "split_kanji_okurigana",
    "tokenize_text",
    "populate_cues_tokens",
    "analyze_word_in_context",
    "lookup_offline",
    "extract_heuristic_phrases",
    "extract_phrases",
]
