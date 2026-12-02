import {
  type GradeVerdict,
  type JaHitMode,
  gradeVocabFlashcard,
  hasKanjiText,
  hiraganaToRomaji,
  katakanaToHiragana,
  normalizeReadingInput,
} from "@/lib/romaji";
import { speak } from "@/lib/speech";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import type { BookmarkItem, FlashcardRating } from "@/types/echo";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Check,
  RotateCcw,
  Volume2,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const JA_MODE_STORAGE_KEY = "echo-flashcard-ja-mode";

export function isSentenceBookmarkItem(item: BookmarkItem): boolean {
  return Boolean(item.cue_text && item.surface.trim() === item.cue_text.trim());
}

export function isBookmarkDue(item: BookmarkItem, nowMs = Date.now()): boolean {
  if (!item.next_review_at) return true;
  const parsed = Date.parse(item.next_review_at);
  if (Number.isNaN(parsed)) return true;
  return parsed <= nowMs;
}

function escapeRegExp(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Mask target word inside meaning so front never leaks the answer */
function sanitizeFrontMeaning(
  meaning: string,
  surface: string,
  contextSurface?: string,
): string {
  const clean = meaning.trim();
  if (!clean) return "请根据下方原句语境回想该词";
  let masked = clean;
  for (const candidate of [contextSurface, surface]) {
    const t = candidate?.trim();
    if (!t || t.length < 2) continue;
    const re = new RegExp(escapeRegExp(t), "gi");
    masked = masked.replace(re, "____");
  }
  masked = masked.trim();
  return masked || "请根据原句语境拼写该词";
}

const CLOZE_STOP_RE =
  /[\s\u3000、。！？!?.,'"“”‘’()（）[\]【】「」『』はがをへもやかねよわぞぜ]/;

/** Build cloze context line ONLY when target, contextSurface, or shared inflected stem can be cleanly masked out */
function maskTarget(
  cueText: string,
  target: string,
  contextSurface?: string,
): { masked: string; found: boolean } {
  const line = cueText.trim();
  const cleanTarget = target.trim();
  const cleanContext = contextSurface?.trim() ?? "";
  if (!line || !cleanTarget || line === cleanTarget) {
    return { masked: "", found: false };
  }

  // 1. Prefer exact / case-insensitive match of inflected contextSurface
  if (cleanContext && cleanContext !== line) {
    if (line.includes(cleanContext)) {
      const re = new RegExp(escapeRegExp(cleanContext), "g");
      return { masked: line.replace(re, " ______ "), found: true };
    }
    const reCi = new RegExp(escapeRegExp(cleanContext), "gi");
    if (reCi.test(line)) {
      return { masked: line.replace(reCi, " ______ "), found: true };
    }
  }

  // 2. Match canonical target directly
  const reTarget = new RegExp(escapeRegExp(cleanTarget), "gi");
  if (reTarget.test(line)) {
    return { masked: line.replace(reTarget, " ______ "), found: true };
  }

  // 3. Fallback: shared prefix stem of length >= 2 (e.g. 申し分 in 申し分ない -> 申し分ありません)
  const lowerLine = line.toLowerCase();
  const lowerTarget = cleanTarget.toLowerCase();
  const isAscii = /^[a-z0-9'-]+$/i.test(cleanTarget);
  const maxPrefix = Math.min(cleanTarget.length - 1, line.length);

  for (let len = maxPrefix; len >= 2; len -= 1) {
    const stem = lowerTarget.slice(0, len);
    const idx = lowerLine.indexOf(stem);
    if (idx < 0) continue;

    let end = idx + len;
    const maxEnd = Math.min(line.length, idx + cleanTarget.length + 6);
    if (isAscii) {
      while (end < maxEnd && /[a-z0-9'-]/i.test(line[end])) {
        end += 1;
      }
    } else {
      while (end < maxEnd && !CLOZE_STOP_RE.test(line[end])) {
        end += 1;
      }
    }
    const masked = `${line.slice(0, idx)} ______ ${line.slice(end)}`;
    return { masked, found: true };
  }

  return { masked: "", found: false };
}

const VERDICT_RANK: Record<GradeVerdict, number> = {
  wrong: 0,
  close: 1,
  exact: 2,
};

function isAnswerCorrect(
  card: BookmarkItem,
  jaMode: JaHitMode,
  primaryInput: string,
  kanjiInput: string,
): GradeVerdict {
  const canonicalVerdict = gradeVocabFlashcard({
    language: card.language,
    surface: card.surface,
    reading: card.reading,
    romaji: card.romaji,
    jaMode,
    primaryInput,
    kanjiInput,
  });

  if (
    canonicalVerdict === "exact" ||
    !card.context_surface ||
    card.context_surface === card.surface
  ) {
    return canonicalVerdict;
  }

  const trimmedPrimary = primaryInput.trim().toLowerCase();
  const trimmedKanji = kanjiInput.trim().toLowerCase();
  const ctxLower = card.context_surface.trim().toLowerCase();
  if (trimmedPrimary === ctxLower || trimmedKanji === ctxLower) {
    return "exact";
  }

  const contextVerdict = gradeVocabFlashcard({
    language: card.language,
    surface: card.context_surface,
    reading: "",
    romaji: "",
    jaMode,
    primaryInput,
    kanjiInput,
  });

  return VERDICT_RANK[contextVerdict] > VERDICT_RANK[canonicalVerdict]
    ? contextVerdict
    : canonicalVerdict;
}

function nextGoodLabel(item: BookmarkItem): string {
  const reps = (item.srs_reps ?? 0) + 1;
  const prevIvl = item.srs_interval_days ?? 0;
  const ease = Math.min(3.0, (item.srs_ease ?? 2.5) + 0.05);
  if (reps === 1) return "1天";
  if (reps === 2) return "3天";
  if (reps === 3) return "7天";
  const days = Math.round(Math.min(180, Math.max(7, prevIvl) * ease));
  return `${days}天`;
}

function nextHardLabel(item: BookmarkItem): string {
  const prevReps = item.srs_reps ?? 0;
  const prevIvl = item.srs_interval_days ?? 0;
  if (prevReps <= 0 || prevIvl < 1) return "1天";
  const days = Math.max(1, Math.round(prevIvl * 1.2));
  return `${days}天`;
}

export function FlashcardDeck() {
  const bookmarksMap = useSession((s) => s.bookmarks);
  const rate = useSession((s) => s.rate);
  const reviewBookmarkCard = useSession((s) => s.reviewBookmarkCard);

  const [jaMode, setJaMode] = useState<JaHitMode>(() => {
    try {
      const saved = localStorage.getItem(JA_MODE_STORAGE_KEY);
      if (saved === "romaji" || saved === "kana" || saved === "kanji_romaji") {
        return saved;
      }
    } catch {
      // ignore storage errors
    }
    return "romaji";
  });

  const allBookmarks = useMemo(() => {
    return Object.values(bookmarksMap).sort((a, b) => {
      const aDue = a.next_review_at ? Date.parse(a.next_review_at) : 0;
      const bDue = b.next_review_at ? Date.parse(b.next_review_at) : 0;
      if (aDue !== bDue) return aDue - bDue;
      return (b.created_at || "").localeCompare(a.created_at || "");
    });
  }, [bookmarksMap]);

  const dueBookmarks = useMemo(
    () => allBookmarks.filter((b) => isBookmarkDue(b)),
    [allBookmarks],
  );

  const hasAnyJaVocab = useMemo(
    () =>
      allBookmarks.some(
        (b) => b.language === "ja" && !isSentenceBookmarkItem(b),
      ),
    [allBookmarks],
  );

  // Stable session queue of bookmark keys
  const [queueKeys, setQueueKeys] = useState<string[]>(() =>
    dueBookmarks.map((b) => b.key),
  );
  const [initialTotal, setInitialTotal] = useState<number>(() =>
    dueBookmarks.length,
  );
  const [completedCount, setCompletedCount] = useState(0);
  const initializedRef = useRef(dueBookmarks.length > 0);

  // Sync newly loaded server bookmarks if deck hasn't started yet
  useEffect(() => {
    if (!initializedRef.current && dueBookmarks.length > 0) {
      initializedRef.current = true;
      setQueueKeys(dueBookmarks.map((b) => b.key));
      setInitialTotal(dueBookmarks.length);
      setCompletedCount(0);
    }
  }, [dueBookmarks]);

  const activeQueue = useMemo(
    () => queueKeys.filter((k) => Boolean(bookmarksMap[k])),
    [queueKeys, bookmarksMap],
  );
  const currentKey = activeQueue[0] ?? null;
  const currentCard = currentKey ? bookmarksMap[currentKey] : null;

  // Card interaction state
  const [revealed, setRevealed] = useState(false);
  const [primaryInput, setPrimaryInput] = useState("");
  const [kanjiInput, setKanjiInput] = useState("");
  const [verdict, setVerdict] = useState<GradeVerdict | "skipped" | null>(null);
  const [swipeExit, setSwipeExit] = useState<FlashcardRating | null>(null);
  const [dragOffset, setDragOffset] = useState<{ x: number; y: number }>({
    x: 0,
    y: 0,
  });
  const dragStartRef = useRef<{ x: number; y: number } | null>(null);

  const primaryInputRef = useRef<HTMLInputElement | null>(null);
  const kanjiInputRef = useRef<HTMLInputElement | null>(null);

  const resetCardState = useCallback(() => {
    setRevealed(false);
    setPrimaryInput("");
    setKanjiInput("");
    setVerdict(null);
    setSwipeExit(null);
    setDragOffset({ x: 0, y: 0 });
  }, []);

  // Focus appropriate input whenever card or jaMode changes on front
  useEffect(() => {
    if (!currentCard || revealed) return;
    if (isSentenceBookmarkItem(currentCard)) return;
    const t = window.setTimeout(() => {
      if (
        currentCard.language === "ja" &&
        jaMode === "kanji_romaji" &&
        hasKanjiText(currentCard.surface)
      ) {
        kanjiInputRef.current?.focus();
      } else {
        primaryInputRef.current?.focus();
      }
    }, 30);
    return () => window.clearTimeout(t);
  }, [currentCard, revealed, jaMode]);

  const changeJaMode = (m: JaHitMode) => {
    setJaMode(m);
    try {
      localStorage.setItem(JA_MODE_STORAGE_KEY, m);
    } catch {
      // ignore
    }
  };

  const revealCard = useCallback(
    (card: BookmarkItem, submitted: boolean) => {
      const isSentence = isSentenceBookmarkItem(card);
      if (!isSentence) {
        const hasAnyTyped =
          Boolean(primaryInput.trim()) || Boolean(kanjiInput.trim());
        if (!submitted || !hasAnyTyped) {
          setVerdict("skipped");
        } else {
          const v = isAnswerCorrect(card, jaMode, primaryInput, kanjiInput);
          setVerdict(v);
        }
      } else {
        setVerdict(null);
      }
      setRevealed(true);
      void speak(card.surface, card.language, rate);
    },
    [jaMode, kanjiInput, primaryInput, rate],
  );

  const commitRating = useCallback(
    (rating: FlashcardRating) => {
      if (!currentCard || swipeExit) return;
      const key = currentCard.key;
      setSwipeExit(rating);
      void reviewBookmarkCard(key, rating);

      window.setTimeout(() => {
        setQueueKeys((prev) => {
          const rest = prev.filter((k) => k !== key);
          return rating === "again" ? [...rest, key] : rest;
        });
        if (rating !== "again") {
          setCompletedCount((c) => c + 1);
        }
        resetCardState();
      }, 170);
    },
    [currentCard, resetCardState, reviewBookmarkCard, swipeExit],
  );

  // Keyboard navigation inside FlashcardDeck
  useEffect(() => {
    if (!currentCard) return;
    const isSentence = isSentenceBookmarkItem(currentCard);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;

      if (!revealed) {
        if (isSentence && (e.key === " " || e.key === "Enter")) {
          e.preventDefault();
          e.stopPropagation();
          revealCard(currentCard, false);
        }
        return;
      }

      // Revealed state: Left = again, Down = hard, Right = good
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        e.stopPropagation();
        commitRating("again");
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        e.stopPropagation();
        commitRating("hard");
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        e.stopPropagation();
        commitRating("good");
      } else if (e.key === "Enter") {
        e.preventDefault();
        e.stopPropagation();
        if (verdict === "exact") {
          commitRating("good");
        } else if (verdict === "close") {
          commitRating("hard");
        } else if (!isSentence) {
          commitRating("again");
        } else {
          commitRating("good");
        }
      } else if (e.key.toLowerCase() === "r" || e.key === " ") {
        e.preventDefault();
        e.stopPropagation();
        void speak(currentCard.surface, currentCard.language, rate);
      }
    };

    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [commitRating, currentCard, rate, revealCard, revealed, verdict]);

  const startPracticeAll = () => {
    const keys = allBookmarks.map((b) => b.key);
    initializedRef.current = true;
    setQueueKeys(keys);
    setInitialTotal(keys.length);
    setCompletedCount(0);
    resetCardState();
  };

  if (allBookmarks.length === 0) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-2 px-6 text-center">
        <p className="text-sm text-foreground">暂无收藏词句可供抽测</p>
        <p className="max-w-sm text-xs text-muted-foreground">
          看剧时在右侧词条面板点按书签收藏生词短语，或在视频下方字幕栏点「收藏」保存整句，即可自动加入遗忘曲线测试池
        </p>
      </div>
    );
  }

  if (!currentCard) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center gap-4 px-6 text-center animate-fade-in">
        <div className="grid size-10 place-items-center rounded-full bg-primary/12 text-primary">
          <Check className="size-5" />
        </div>
        <div className="space-y-1">
          <p className="text-sm font-medium text-foreground">
            今日待复习已全部清零
          </p>
          <p className="text-xs text-muted-foreground">
            本轮共巩固 {completedCount} 项 · 收藏库共 {allBookmarks.length} 项将按遗忘曲线按时提醒
          </p>
        </div>
        <button
          type="button"
          data-ocid="notebook.flashcard.practice_all.button"
          onClick={startPracticeAll}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border px-3 text-xs text-foreground transition-smooth hover:bg-secondary"
        >
          <RotateCcw className="size-3.5" />
          <span>提前加练全部（{allBookmarks.length}）</span>
        </button>
      </div>
    );
  }

  const isSentence = isSentenceBookmarkItem(currentCard);
  const isJa = currentCard.language === "ja";
  const resolvedHira = isJa
    ? currentCard.reading || katakanaToHiragana(currentCard.surface)
    : "";
  const resolvedRomaji = isJa
    ? currentCard.romaji || hiraganaToRomaji(resolvedHira)
    : "";
  const cloze = !isSentence
    ? maskTarget(
        currentCard.cue_text,
        currentCard.surface,
        currentCard.context_surface,
      )
    : { masked: "", found: false };
  const hasVariantContext = Boolean(
    !isSentence &&
      currentCard.context_surface &&
      currentCard.context_surface !== currentCard.surface,
  );
  const liveHiraPreview =
    isJa && jaMode !== "kana" && /[a-z]/i.test(primaryInput)
      ? normalizeReadingInput(primaryInput)
      : "";

  const progressTotal = Math.max(initialTotal, completedCount + activeQueue.length);

  return (
    <div className="flex min-h-0 flex-1 flex-col justify-between px-6 py-4 select-none">
      {/* Top status & Japanese hit-mode bar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5 text-xs text-muted-foreground">
          <span className="font-mono tabular text-foreground">
            {completedCount + 1} / {progressTotal}
          </span>
          <span>剩余 {activeQueue.length} 项</span>
          {(currentCard.srs_reps ?? 0) > 0 && (
            <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px]">
              已连对 {currentCard.srs_reps} 次
            </span>
          )}
        </div>

        {hasAnyJaVocab && (
          <div
            role="group"
            aria-label="日语拼写命中模式"
            className="inline-flex rounded-md bg-secondary/70 p-0.5 text-[11px]"
          >
            {(
              [
                ["romaji", "纯罗马字"],
                ["kana", "纯假名"],
                ["kanji_romaji", "汉字+罗马字"],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                onClick={() => changeJaMode(val)}
                className={cn(
                  "rounded px-2 py-0.5 transition-smooth",
                  jaMode === val
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Center Flashcard */}
      <div className="my-3 flex min-h-0 flex-1 items-center justify-center">
        <div
          data-ocid="notebook.flashcard.card"
          onPointerDown={(e) => {
            if (!revealed) return;
            dragStartRef.current = { x: e.clientX, y: e.clientY };
          }}
          onPointerMove={(e) => {
            if (!revealed || !dragStartRef.current) return;
            setDragOffset({
              x: e.clientX - dragStartRef.current.x,
              y: Math.max(0, e.clientY - dragStartRef.current.y),
            });
          }}
          onPointerUp={() => {
            if (!revealed || !dragStartRef.current) return;
            const { x, y } = dragOffset;
            dragStartRef.current = null;
            if (x <= -65) {
              commitRating("again");
            } else if (x >= 65) {
              commitRating("good");
            } else if (y >= 55) {
              commitRating("hard");
            } else {
              setDragOffset({ x: 0, y: 0 });
            }
          }}
          onPointerLeave={() => {
            if (dragStartRef.current) {
              dragStartRef.current = null;
              setDragOffset({ x: 0, y: 0 });
            }
          }}
          onClick={() => {
            if (!revealed && isSentence) {
              revealCard(currentCard, false);
            }
          }}
          style={
            revealed && (dragOffset.x !== 0 || dragOffset.y !== 0) && !swipeExit
              ? {
                  transform: `translate(${dragOffset.x * 0.45}px, ${dragOffset.y * 0.35}px) rotate(${dragOffset.x * 0.03}deg)`,
                }
              : undefined
          }
          className={cn(
            "relative flex w-full max-w-xl flex-col justify-between rounded-xl border bg-background/80 p-6 shadow-xs transition-all duration-150",
            isSentence && !revealed && "cursor-pointer hover:border-ring/50",
            swipeExit === "again" && "-translate-x-12 -rotate-2 opacity-0",
            swipeExit === "hard" && "translate-y-8 opacity-0",
            swipeExit === "good" && "translate-x-12 rotate-2 opacity-0",
          )}
        >
          {/* Card Header Tag */}
          <div className="mb-4 flex items-center justify-between text-[11px] text-muted-foreground">
            <span className="rounded bg-secondary px-2 py-0.5 font-mono">
              {currentCard.language.toUpperCase()} ·{" "}
              {isSentence ? "整句闪卡" : "词条拼写"}
            </span>

            {revealed && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  void speak(currentCard.surface, currentCard.language, rate);
                }}
                title="重播发音 (R / Space)"
                className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
              >
                <Volume2 className="size-3.5 text-primary" />
                <span>发音</span>
              </button>
            )}
          </div>

          {!revealed ? (
            /* ================= FRONT (NO WORD LEAK) ================= */
            <div className="space-y-5 py-2">
              <div className="space-y-2.5">
                <div className="flex flex-wrap items-baseline gap-2">
                  <p className="text-lg font-medium leading-relaxed text-foreground select-text">
                    {isSentence
                      ? currentCard.meaning || "请回想这句台词的原句表达"
                      : sanitizeFrontMeaning(
                          currentCard.meaning,
                          currentCard.surface,
                          currentCard.context_surface,
                        )}
                  </p>
                  {hasVariantContext && (
                    <span className="rounded-full border border-primary/35 bg-primary/10 px-2 py-0.5 text-[10px] font-medium text-primary">
                      请答原型
                    </span>
                  )}
                </div>

                {!isSentence && cloze.found && (
                  <p
                    lang={currentCard.language}
                    className="rounded-md bg-secondary/45 px-3 py-2 font-display text-sm leading-relaxed text-muted-foreground select-text"
                  >
                    {cloze.masked}
                  </p>
                )}
              </div>

              {isSentence ? (
                <div className="pt-3 text-center">
                  <button
                    type="button"
                    data-ocid="notebook.flashcard.flip.button"
                    onClick={(e) => {
                      e.stopPropagation();
                      revealCard(currentCard, false);
                    }}
                    className="inline-flex h-9 items-center gap-2 rounded-md bg-secondary px-4 text-xs text-foreground transition-smooth hover:bg-muted"
                  >
                    <span>翻开查看原句</span>
                    <span className="font-mono text-[10px] text-muted-foreground">
                      Space / Enter
                    </span>
                  </button>
                </div>
              ) : (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    revealCard(currentCard, true);
                  }}
                  className="space-y-2.5 pt-1"
                >
                  {isJa &&
                  jaMode === "kanji_romaji" &&
                  hasKanjiText(currentCard.surface) ? (
                    <div className="grid grid-cols-2 gap-2">
                      <input
                        ref={kanjiInputRef}
                        type="text"
                        value={kanjiInput}
                        onChange={(e) => setKanjiInput(e.target.value)}
                        placeholder="词形（含汉字）"
                        autoComplete="off"
                        spellCheck={false}
                        className="h-10 rounded-md border bg-background px-3 font-display text-sm text-foreground placeholder:font-body placeholder:text-xs placeholder:text-muted-foreground/60 focus:border-primary focus:outline-none"
                      />
                      <input
                        ref={primaryInputRef}
                        type="text"
                        value={primaryInput}
                        onChange={(e) => setPrimaryInput(e.target.value)}
                        placeholder="罗马音读音 (如 makikaeshi)"
                        autoComplete="off"
                        spellCheck={false}
                        className="h-10 rounded-md border bg-background px-3 font-mono text-sm text-foreground placeholder:font-body placeholder:text-xs placeholder:text-muted-foreground/60 focus:border-primary focus:outline-none"
                      />
                    </div>
                  ) : (
                    <div className="relative flex items-center">
                      <input
                        ref={primaryInputRef}
                        type="text"
                        value={primaryInput}
                        onChange={(e) => setPrimaryInput(e.target.value)}
                        placeholder={
                          !isJa
                            ? "输入英文拼写，按 Enter 判分（直接 Enter 看答案）"
                            : jaMode === "kana"
                              ? "输入平假名读音，按 Enter 判分"
                              : "直接敲纯罗马字（免切输入法），按 Enter 判分"
                        }
                        autoComplete="off"
                        spellCheck={false}
                        data-ocid="notebook.flashcard.answer.input"
                        className="h-10 w-full rounded-md border bg-background px-3 pr-24 font-mono text-sm text-foreground placeholder:font-body placeholder:text-xs placeholder:text-muted-foreground/60 focus:border-primary focus:outline-none"
                      />
                      {liveHiraPreview && (
                        <span
                          lang="ja"
                          className="pointer-events-none absolute right-3 max-w-[45%] truncate font-display text-xs text-primary"
                        >
                          {liveHiraPreview}
                        </span>
                      )}
                    </div>
                  )}

                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>
                      {primaryInput.trim() || kanjiInput.trim()
                        ? "按 Enter 校验拼写"
                        : "想不起来可直接按 Enter 翻看答案"}
                    </span>
                    <button
                      type="submit"
                      data-ocid="notebook.flashcard.submit.button"
                      className="h-7 rounded bg-primary px-3 text-xs font-medium text-primary-foreground transition-smooth hover:opacity-90"
                    >
                      {primaryInput.trim() || kanjiInput.trim()
                        ? "核对"
                        : "看答案"}
                    </button>
                  </div>
                </form>
              )}
            </div>
          ) : (
            /* ================= BACK (ANSWER + CONTEXT) ================= */
            <div className="space-y-3.5 py-1 select-text animate-fade-in">
              {!isSentence && verdict && (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  {verdict === "exact" ? (
                    <span className="inline-flex items-center gap-1 rounded bg-primary/12 px-2 py-0.5 font-medium text-primary">
                      ✓ 拼写精准命中
                    </span>
                  ) : verdict === "close" ? (
                    <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 px-2 py-0.5 font-medium text-amber-600 dark:text-amber-400">
                      ≈ 接近正确（你输入：{primaryInput || kanjiInput}）
                    </span>
                  ) : verdict === "skipped" ? (
                    <span className="rounded bg-secondary px-2 py-0.5 text-muted-foreground">
                      已揭晓答案
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded bg-destructive/12 px-2 py-0.5 text-destructive">
                      ✗ 未命中（你输入：{primaryInput || kanjiInput}）
                    </span>
                  )}
                </div>
              )}

              <div className="space-y-1">
                <div className="flex flex-wrap items-baseline gap-2">
                  <p
                    lang={currentCard.language}
                    className={cn(
                      "font-display text-foreground",
                      isSentence ? "text-xl leading-relaxed" : "text-2xl",
                    )}
                  >
                    {currentCard.surface}
                  </p>
                  {hasVariantContext && (
                    <span
                      lang={currentCard.language}
                      className="rounded bg-primary/10 px-1.5 py-0.5 text-[11px] text-primary"
                    >
                      剧中：{currentCard.context_surface}
                    </span>
                  )}
                </div>

                {isJa && (resolvedHira || resolvedRomaji) && (
                  <p className="flex flex-wrap items-center gap-2 font-mono text-xs text-primary">
                    {resolvedHira && <span lang="ja">{resolvedHira}</span>}
                    {resolvedRomaji && (
                      <span className="text-muted-foreground">
                        {resolvedRomaji}
                      </span>
                    )}
                  </p>
                )}
              </div>

              {currentCard.meaning && (
                <p className="text-sm text-foreground/85">
                  {currentCard.meaning}
                </p>
              )}

              {!isSentence && currentCard.usage_note && (
                <div
                  lang={currentCard.language}
                  className="whitespace-pre-wrap rounded-md border border-border/70 bg-secondary/30 px-3 py-2 text-xs leading-relaxed text-foreground/85"
                >
                  {currentCard.usage_note}
                </div>
              )}

              {!isSentence && currentCard.cue_text && (
                <p
                  lang={currentCard.language}
                  className="rounded-md bg-secondary/45 px-3 py-2 text-xs leading-relaxed text-muted-foreground"
                >
                  {currentCard.cue_text}
                </p>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Bottom Swipe / Keyboard Rating Bar */}
      <div className="pt-1">
        {revealed ? (
          <div className="grid grid-cols-3 gap-2.5 animate-fade-in">
            <button
              type="button"
              data-ocid="notebook.flashcard.again.button"
              onClick={() => commitRating("again")}
              className={cn(
                "flex h-10 items-center justify-center gap-1.5 rounded-lg border px-3 text-xs transition-smooth hover:bg-destructive/10 hover:text-destructive",
                verdict === "wrong" || verdict === "skipped"
                  ? "border-destructive/50 bg-destructive/8 text-foreground"
                  : "text-muted-foreground",
              )}
            >
              <ArrowLeft className="size-3.5 shrink-0" />
              <span>未掌握</span>
              <span className="font-mono text-[10px] opacity-70">本轮重测</span>
            </button>

            <button
              type="button"
              data-ocid="notebook.flashcard.hard.button"
              onClick={() => commitRating("hard")}
              className={cn(
                "flex h-10 items-center justify-center gap-1.5 rounded-lg border px-3 text-xs transition-smooth hover:bg-secondary hover:text-foreground",
                verdict === "close"
                  ? "border-amber-500/50 bg-amber-500/10 text-foreground"
                  : "text-muted-foreground",
              )}
            >
              <ArrowDown className="size-3.5 shrink-0" />
              <span>模糊</span>
              <span className="font-mono text-[10px] opacity-70">
                {nextHardLabel(currentCard)}
              </span>
            </button>

            <button
              type="button"
              data-ocid="notebook.flashcard.good.button"
              onClick={() => commitRating("good")}
              className={cn(
                "flex h-10 items-center justify-center gap-1.5 rounded-lg border px-3 text-xs transition-smooth hover:bg-primary/15 hover:text-foreground",
                verdict === "exact"
                  ? "border-primary/60 bg-primary/12 font-medium text-foreground"
                  : "text-muted-foreground",
              )}
            >
              <span>已掌握</span>
              <span className="font-mono text-[10px] opacity-75">
                {nextGoodLabel(currentCard)}
              </span>
              <ArrowRight className="size-3.5 shrink-0" />
            </button>
          </div>
        ) : (
          <div className="flex h-10 items-center justify-center text-[11px] text-muted-foreground/75">
            揭晓答案后：键盘 ← 未掌握 · ↓ 模糊 · → 已掌握（或鼠标左右/向下拖拽卡片）
          </div>
        )}
      </div>
    </div>
  );
}
