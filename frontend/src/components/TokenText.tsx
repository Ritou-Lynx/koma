import { cn } from "@/lib/utils";
import { bookmarkKey, useSession } from "@/store/useSession";
import type { Cue, Language, PhraseChunk, RubyToken } from "@/types/echo";
import { Fragment, type KeyboardEvent, type ReactNode, useMemo } from "react";

interface PositionedRuby {
  start: number;
  end: number;
  surface: string;
  reading: string;
}

interface NormalizedPhrase {
  phraseIndex: number;
  start: number;
  end: number;
  markerOrder: number;
  phrase: PhraseChunk;
}

type TopInterval =
  | { kind: "plain"; start: number; end: number }
  | {
      kind: "phrase";
      start: number;
      end: number;
      phraseIndex: number;
      markerOrder: number;
      phrase: PhraseChunk;
    };

interface WordSegment {
  start: number;
  end: number;
  surface: string;
  isWord: boolean;
}

interface NativeSegmenterItem {
  segment: string;
  index: number;
  isWordLike?: boolean;
}

interface NativeSegmenter {
  segment(input: string): Iterable<NativeSegmenterItem>;
}

const segmenterCache = new Map<string, NativeSegmenter | null>();

function getWordSegmenter(language: Language): NativeSegmenter | null {
  if (segmenterCache.has(language)) {
    return segmenterCache.get(language) ?? null;
  }
  const SegCtor = (
    Intl as unknown as {
      Segmenter?: new (
        locales?: string,
        options?: { granularity?: "word" | "grapheme" | "sentence" },
      ) => NativeSegmenter;
    }
  ).Segmenter;

  if (!SegCtor) {
    segmenterCache.set(language, null);
    return null;
  }
  try {
    const inst = new SegCtor(language === "ja" ? "ja-JP" : "en-US", {
      granularity: "word",
    });
    segmenterCache.set(language, inst);
    return inst;
  } catch {
    segmenterCache.set(language, null);
    return null;
  }
}

const WORD_FALLBACK_RE =
  /[A-Za-z0-9']+|[0-9]+|[\u4E00-\u9FFF\u3400-\u4DBF々]+|[\u3040-\u309F]+|[\u30A0-\u30FFー]+/g;

const HAS_KANJI_RE = /[\u4E00-\u9FFF\u3400-\u4DBF々]/;
const PURE_HIRAGANA_RE = /^[\u3040-\u309F]+$/;

// Standalone Japanese particles / copulas that should NOT be glued onto a preceding noun/kanji
const JA_STANDALONE_PARTICLES = new Set([
  "は",
  "が",
  "を",
  "に",
  "へ",
  "と",
  "で",
  "の",
  "も",
  "や",
  "か",
  "ね",
  "よ",
  "な",
  "わ",
  "ぞ",
  "ぜ",
  "さ",
  "から",
  "まで",
  "より",
  "だけ",
  "しか",
  "ばかり",
  "ほど",
  "くらい",
  "ぐらい",
  "こそ",
  "さえ",
  "でも",
  "とか",
  "かも",
  "だ",
  "です",
  "だった",
  "でした",
  "だろう",
  "でしょう",
  "だから",
  "だけど",
  "けれど",
  "けど",
  "のに",
  "ので",
  "なら",
]);

// Verb / adjective okurigana & auxiliary continuations (e.g. 蔑 + ま + れる -> 蔑まれる)
const JA_INFLECTION_SUFFIX_RE =
  /^(?:[いきぎしじちぢにひびぴみりえけげせぜてでねへべぺめれあかがさざただなはばぱまやらわっん]|(?:[あ-ん])?(?:れる|られる|せる|させる|れ|られ|せ|させ|ない|なかった|なくて|なければ|たい|たかった|たくて|た|だ|て|で|てる|でる|ちゃう|じゃう|ちゃった|じゃった|とく|どく|ます|ました|ません|よう|まい|すぎる|やすい|にくい|っぱなし)|つけ(?:る|た|て|ない)?|[めえけげせぜてでねへべぺれ](?:る|た|て|ない)|[くぐすつぬぶむるう](?:な)?)$/;

function shouldMergeJapaneseInflection(prevSurface: string, nextSurface: string): boolean {
  // Only repair morphological splits where Intl.Segmenter breaks a single grammatical form in half
  if (prevSurface === "だっ" && (nextSurface === "た" || nextSurface === "たら")) {
    return true;
  }
  if (
    prevSurface === "じゃ" &&
    (nextSurface === "ない" || nextSurface === "なかった" || nextSurface === "ありません")
  ) {
    return true;
  }
  if (
    prevSurface === "ん" &&
    (nextSurface === "だ" || nextSurface === "です" || nextSurface === "だろう" || nextSurface === "でしょう")
  ) {
    return true;
  }

  if (!HAS_KANJI_RE.test(prevSurface)) return false;
  if (!PURE_HIRAGANA_RE.test(nextSurface)) return false;
  if (JA_STANDALONE_PARTICLES.has(nextSurface)) return false;
  return JA_INFLECTION_SUFFIX_RE.test(nextSurface);
}

function hasActiveTextSelection(): boolean {
  if (typeof window === "undefined") return false;
  const sel = window.getSelection();
  return Boolean(sel && sel.toString().trim().length > 0);
}

function buildPositionedRuby(text: string, tokens: RubyToken[]): PositionedRuby[] {
  if (!tokens || tokens.length === 0) {
    return [{ start: 0, end: text.length, surface: text, reading: "" }];
  }
  const joined = tokens.map((t) => t.surface).join("");
  if (joined === text) {
    const out: PositionedRuby[] = [];
    let cursor = 0;
    for (const t of tokens) {
      if (!t.surface) continue;
      const end = cursor + t.surface.length;
      out.push({
        start: cursor,
        end,
        surface: t.surface,
        reading: t.reading ?? "",
      });
      cursor = end;
    }
    return out;
  }

  const out: PositionedRuby[] = [];
  let searchFrom = 0;
  for (const t of tokens) {
    if (!t.surface || !t.reading) continue;
    const found = text.indexOf(t.surface, searchFrom);
    if (found >= 0) {
      if (found > searchFrom) {
        out.push({
          start: searchFrom,
          end: found,
          surface: text.slice(searchFrom, found),
          reading: "",
        });
      }
      const end = found + t.surface.length;
      out.push({
        start: found,
        end,
        surface: t.surface,
        reading: t.reading,
      });
      searchFrom = end;
    }
  }
  if (searchFrom < text.length) {
    out.push({
      start: searchFrom,
      end: text.length,
      surface: text.slice(searchFrom),
      reading: "",
    });
  }
  return out;
}

function buildTopIntervals(text: string, phrases: PhraseChunk[]): TopInterval[] {
  if (!phrases || phrases.length === 0) {
    return text.length > 0 ? [{ kind: "plain", start: 0, end: text.length }] : [];
  }

  const candidates: Omit<NormalizedPhrase, "markerOrder">[] = [];
  phrases.forEach((p, idx) => {
    let start = p.char_start;
    let end = p.char_end;
    if (
      start < 0 ||
      end > text.length ||
      start >= end ||
      (p.surface && text.slice(start, end) !== p.surface)
    ) {
      const fallbackIdx = p.surface ? text.indexOf(p.surface) : -1;
      if (fallbackIdx >= 0) {
        start = fallbackIdx;
        end = fallbackIdx + p.surface.length;
      } else {
        return;
      }
    }
    candidates.push({ phraseIndex: idx, start, end, phrase: p });
  });

  candidates.sort((a, b) => a.start - b.start || b.end - a.end);

  const accepted: NormalizedPhrase[] = [];
  let cursor = 0;
  for (const c of candidates) {
    if (c.start < cursor) continue;
    const markerOrder = (accepted.length % 4) + 1;
    accepted.push({ ...c, markerOrder });
    cursor = c.end;
  }

  const intervals: TopInterval[] = [];
  let pos = 0;
  for (const p of accepted) {
    if (p.start > pos) {
      intervals.push({ kind: "plain", start: pos, end: p.start });
    }
    intervals.push({
      kind: "phrase",
      start: p.start,
      end: p.end,
      phraseIndex: p.phraseIndex,
      markerOrder: p.markerOrder,
      phrase: p.phrase,
    });
    pos = p.end;
  }
  if (pos < text.length) {
    intervals.push({ kind: "plain", start: pos, end: text.length });
  }
  return intervals;
}

function segmentPlainRange(
  fullText: string,
  rangeStart: number,
  rangeEnd: number,
  language: Language,
  rubySpans: PositionedRuby[],
): WordSegment[] {
  const slice = fullText.slice(rangeStart, rangeEnd);
  if (!slice) return [];

  const rawSegs: WordSegment[] = [];
  const segmenter = getWordSegmenter(language);

  if (segmenter) {
    for (const item of segmenter.segment(slice)) {
      const start = rangeStart + item.index;
      const end = start + item.segment.length;
      rawSegs.push({
        start,
        end,
        surface: item.segment,
        isWord: Boolean(item.isWordLike),
      });
    }
  } else {
    let last = 0;
    for (const m of slice.matchAll(WORD_FALLBACK_RE)) {
      const idx = m.index ?? 0;
      if (idx > last) {
        rawSegs.push({
          start: rangeStart + last,
          end: rangeStart + idx,
          surface: slice.slice(last, idx),
          isWord: false,
        });
      }
      rawSegs.push({
        start: rangeStart + idx,
        end: rangeStart + idx + m[0].length,
        surface: m[0],
        isWord: true,
      });
      last = idx + m[0].length;
    }
    if (last < slice.length) {
      rawSegs.push({
        start: rangeStart + last,
        end: rangeEnd,
        surface: slice.slice(last),
        isWord: false,
      });
    }
  }

  // Merge split kanji ruby spans AND Japanese kanji + okurigana/passive/auxiliary chains (e.g. 蔑 + ま + れる -> 蔑まれる)
  const merged: WordSegment[] = [];
  for (const seg of rawSegs) {
    const prev = merged[merged.length - 1];
    const splitsRuby =
      prev &&
      prev.isWord &&
      seg.isWord &&
      rubySpans.some(
        (r) => r.reading && r.start < prev.end && r.end > prev.end,
      );
    const mergesInflection =
      language === "ja" &&
      prev &&
      prev.isWord &&
      seg.isWord &&
      prev.end === seg.start &&
      shouldMergeJapaneseInflection(prev.surface, seg.surface);

    if (prev && (splitsRuby || mergesInflection)) {
      prev.end = seg.end;
      prev.surface = fullText.slice(prev.start, prev.end);
    } else {
      merged.push({ ...seg });
    }
  }

  return merged;
}

function renderSliceWithRuby(
  start: number,
  end: number,
  fullText: string,
  rubySpans: PositionedRuby[],
  showRuby: boolean,
): ReactNode {
  const nodes: ReactNode[] = [];
  for (let i = 0; i < rubySpans.length; i++) {
    const r = rubySpans[i];
    if (r.end <= start) continue;
    if (r.start >= end) break;

    const overlapStart = Math.max(start, r.start);
    const overlapEnd = Math.min(end, r.end);
    const sub = fullText.slice(overlapStart, overlapEnd);

    if (showRuby && r.reading && overlapStart === r.start && overlapEnd === r.end) {
      nodes.push(
        <ruby key={`${r.start}-${r.end}`}>
          {sub}
          <rt>{r.reading}</rt>
        </ruby>,
      );
    } else {
      nodes.push(<Fragment key={`${overlapStart}-${overlapEnd}`}>{sub}</Fragment>);
    }
  }
  return nodes;
}

export interface TokenTextProps {
  cue: Cue;
  language: Language;
  interactive?: boolean;
  showRuby?: boolean;
  className?: string;
}

export function TokenText({
  cue,
  language,
  interactive = false,
  showRuby = false,
  className,
}: TokenTextProps) {
  const bookmarks = useSession((s) => s.bookmarks);
  const selection = useSession((s) => s.selection);
  const selectPhrase = useSession((s) => s.selectPhrase);
  const selectWord = useSession((s) => s.selectWord);
  const clearSelection = useSession((s) => s.clearSelection);

  const { rubySpans, intervals } = useMemo(() => {
    const spans = buildPositionedRuby(cue.text, cue.tokens);
    const ivs = buildTopIntervals(cue.text, cue.phrases);
    return { rubySpans: spans, intervals: ivs };
  }, [cue.text, cue.tokens, cue.phrases]);

  const onKeyActivate = (e: KeyboardEvent, fn: () => void) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      e.stopPropagation();
      fn();
    }
  };

  return (
    <span className={className}>
      {intervals.map((iv) => {
        if (iv.kind === "phrase") {
          const marked = Boolean(
            bookmarks[bookmarkKey(language, iv.phrase.surface)],
          );
          const active =
            selection?.kind === "phrase" &&
            selection.cueIndex === cue.index &&
            selection.phraseIndex === iv.phraseIndex;
          const inner = renderSliceWithRuby(
            iv.start,
            iv.end,
            cue.text,
            rubySpans,
            showRuby,
          );
          const phraseCls = cn(
            `chunk-phrase marker-${iv.markerOrder}`,
            active && "chunk-phrase-active",
            marked && "mark-new",
          );

          if (!interactive) {
            return (
              <span key={`p-${iv.start}`} className={phraseCls}>
                {inner}
              </span>
            );
          }

          const triggerPhrase = () => {
            if (active) {
              clearSelection();
            } else {
              selectPhrase(cue.index, iv.phraseIndex);
            }
          };

          return (
            <span
              key={`p-${iv.start}`}
              role="button"
              tabIndex={0}
              data-ocid={`subtitle.phrase.${iv.phraseIndex + 1}`}
              onClick={(e) => {
                if (hasActiveTextSelection()) return;
                e.stopPropagation();
                triggerPhrase();
              }}
              onKeyDown={(e) => onKeyActivate(e, triggerPhrase)}
              className="cursor-pointer rounded-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <span className={phraseCls}>{inner}</span>
            </span>
          );
        }

        if (!interactive) {
          return (
            <Fragment key={`t-${iv.start}`}>
              {renderSliceWithRuby(
                iv.start,
                iv.end,
                cue.text,
                rubySpans,
                showRuby,
              )}
            </Fragment>
          );
        }

        const wordSegs = segmentPlainRange(
          cue.text,
          iv.start,
          iv.end,
          language,
          rubySpans,
        );

        return (
          <Fragment key={`t-${iv.start}`}>
            {wordSegs.map((seg) => {
              const inner = renderSliceWithRuby(
                seg.start,
                seg.end,
                cue.text,
                rubySpans,
                showRuby,
              );
              if (!seg.isWord) {
                return <Fragment key={`w-${seg.start}`}>{inner}</Fragment>;
              }

              const marked = Boolean(
                bookmarks[bookmarkKey(language, seg.surface)],
              );
              const active =
                selection?.kind === "word" &&
                selection.cueIndex === cue.index &&
                selection.charStart === seg.start;

              const triggerWord = () => {
                if (active) {
                  clearSelection();
                } else {
                  void selectWord(cue.index, seg.surface, seg.start, seg.end);
                }
              };

              return (
                <span
                  key={`w-${seg.start}`}
                  role="button"
                  tabIndex={0}
                  data-ocid={`subtitle.word.${seg.start}`}
                  onClick={(e) => {
                    if (hasActiveTextSelection()) return;
                    e.stopPropagation();
                    triggerWord();
                  }}
                  onKeyDown={(e) => onKeyActivate(e, triggerWord)}
                  className="cursor-pointer rounded-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                >
                  <span
                    className={cn(
                      "chunk-word rounded-sm transition-smooth",
                      active && "bg-secondary",
                      marked && "mark-new",
                    )}
                  >
                    {inner}
                  </span>
                </span>
              );
            })}
          </Fragment>
        );
      })}
    </span>
  );
}
