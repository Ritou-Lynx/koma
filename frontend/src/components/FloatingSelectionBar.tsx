import { echoApi } from "@/lib/api";
import {
  hasKanjiText,
  katakanaToHiragana,
  normalizeReadingInput,
} from "@/lib/romaji";
import { cueIndexAt } from "@/lib/time";
import { cn } from "@/lib/utils";
import {
  bookmarkKey,
  sessionKeyOf,
  useSession,
  wordCacheKey,
} from "@/store/useSession";
import type {
  CanonicalFormResponse,
  Cue,
  KnowledgeNoteItem,
  PhraseChunk,
} from "@/types/echo";
import {
  Bookmark,
  Check,
  Highlighter,
  Loader2,
  MessageCircle,
  NotebookPen,
  Pin,
  RefreshCw,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

type SelectionZone = "subtitle" | "reading" | "ai-chat" | "global";
type BarMode = "bar" | "bookmark" | "phrase" | "clip-note";

interface CapturedRect {
  top: number;
  bottom: number;
  left: number;
  width: number;
}

interface CapturedSelection {
  text: string;
  zone: SelectionZone;
  rect: CapturedRect;
}

function isEditableElement(node: Node | null): boolean {
  if (!node) return false;
  const el =
    node instanceof HTMLElement ? node : node.parentElement;
  if (!el) return false;
  return Boolean(
    el.closest("input, textarea, select, [contenteditable='true']"),
  );
}

function inferReadingFromCueTokens(cue: Cue | undefined, target: string): string {
  if (!cue || !target || !cue.tokens?.length) return "";
  const joined = cue.tokens.map((t) => t.surface).join("");
  if (joined !== cue.text) return "";
  const start = cue.text.indexOf(target);
  if (start < 0) return "";
  const end = start + target.length;
  let cursor = 0;
  let reading = "";
  for (const tok of cue.tokens) {
    const tStart = cursor;
    const tEnd = cursor + tok.surface.length;
    cursor = tEnd;
    if (tEnd <= start || tStart >= end) continue;
    if (tStart >= start && tEnd <= end) {
      reading +=
        tok.reading && hasKanjiText(tok.surface)
          ? tok.reading
          : katakanaToHiragana(tok.surface);
    } else {
      const slice = tok.surface.slice(
        Math.max(0, start - tStart),
        Math.min(tok.surface.length, end - tStart),
      );
      reading += hasKanjiText(slice) ? "" : katakanaToHiragana(slice);
    }
  }
  return reading;
}

export function FloatingSelectionBar() {
  const data = useSession((s) => s.data);
  const currentTime = useSession((s) => s.currentTime);
  const selection = useSession((s) => s.selection);
  const bookmarks = useSession((s) => s.bookmarks);
  const wordCache = useSession((s) => s.wordCache);
  const sessionId = useSession((s) => s.sessionId);
  const title = useSession((s) => s.title);
  const upsertBookmark = useSession((s) => s.upsertBookmark);
  const directUpdateCue = useSession((s) => s.directUpdateCue);
  const prefillAskInput = useSession((s) => s.prefillAskInput);

  const cues = data.cues;
  const activePos = Math.max(0, cueIndexAt(cues, currentTime));
  const cue = cues[activePos];
  const language = data.language;
  const isJa = language === "ja";

  const barRef = useRef<HTMLDivElement>(null);
  const [captured, setCaptured] = useState<CapturedSelection | null>(null);
  const [mode, setMode] = useState<BarMode>("bar");

  // Bookmark mini-card state
  const [canon, setCanon] = useState<CanonicalFormResponse | null>(null);
  const [canonLoading, setCanonLoading] = useState(false);
  const [bmSurface, setBmSurface] = useState("");
  const [bmReading, setBmReading] = useState("");
  const [bmMeaning, setBmMeaning] = useState("");
  const [bmNote, setBmNote] = useState("");
  const [bmSaving, setBmSaving] = useState(false);

  // Phrase mini-form state
  const [phraseReading, setPhraseReading] = useState("");
  const [phraseMeaning, setPhraseMeaning] = useState("");
  const [phraseNote, setPhraseNote] = useState("");

  // Clip-to-note mini-form state
  const [clipTitle, setClipTitle] = useState("");
  const [clipText, setClipText] = useState("");
  const [recentNotes, setRecentNotes] = useState<KnowledgeNoteItem[]>([]);
  const [clipSaving, setClipSaving] = useState(false);

  // Pin-to-card loading state
  const [pinning, setPinning] = useState(false);

  const modeRef = useRef<BarMode>(mode);
  modeRef.current = mode;

  const dismiss = useCallback((clearNative = false) => {
    setCaptured(null);
    setMode("bar");
    setCanon(null);
    if (clearNative && typeof window !== "undefined") {
      window.getSelection()?.removeAllRanges();
    }
  }, []);

  const readBrowserSelection = useCallback(() => {
    if (modeRef.current !== "bar") return;
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      setCaptured(null);
      return;
    }

    const activeEl = document.activeElement;
    if (
      isEditableElement(activeEl) ||
      isEditableElement(sel.anchorNode) ||
      isEditableElement(sel.focusNode)
    ) {
      return;
    }

    const anchorEl =
      sel.anchorNode instanceof HTMLElement
        ? sel.anchorNode
        : sel.anchorNode?.parentElement;
    if (!anchorEl) {
      setCaptured(null);
      return;
    }
    if (
      anchorEl.closest("[data-floating-selection-bar]") ||
      anchorEl.closest("button, [role='menuitem'], [role='option']")
    ) {
      return;
    }

    const zoneEl = anchorEl.closest("[data-selection-zone]");
    const rawAttr = zoneEl?.getAttribute("data-selection-zone");
    const resolvedZone: SelectionZone =
      rawAttr === "subtitle" || rawAttr === "reading" || rawAttr === "ai-chat"
        ? rawAttr
        : "global";

    const text = sel.toString().trim();
    if (!text) {
      setCaptured(null);
      return;
    }
    if (resolvedZone !== "ai-chat" && text.length > 120) {
      setCaptured(null);
      return;
    }

    const range = sel.getRangeAt(0);
    const rect = range.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      setCaptured(null);
      return;
    }

    setCaptured({
      text,
      zone: resolvedZone,
      rect: {
        top: rect.top,
        bottom: rect.bottom,
        left: rect.left,
        width: rect.width,
      },
    });
  }, []);

  useEffect(() => {
    let timer: number | null = null;
    const scheduleRead = () => {
      if (timer !== null) window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        timer = null;
        readBrowserSelection();
      }, 15);
    };

    const onMouseUp = (e: MouseEvent) => {
      if (barRef.current?.contains(e.target as Node)) return;
      scheduleRead();
    };
    const onKeyUp = () => scheduleRead();
    const onSelectionChange = () => {
      if (modeRef.current !== "bar") return;
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !sel.toString().trim()) {
        setCaptured(null);
      }
    };
    const onPointerDown = (e: PointerEvent) => {
      if (barRef.current?.contains(e.target as Node)) return;
      if (modeRef.current !== "bar") {
        dismiss(false);
      }
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && (captured || modeRef.current !== "bar")) {
        dismiss(false);
      }
    };

    document.addEventListener("mouseup", onMouseUp);
    document.addEventListener("keyup", onKeyUp);
    document.addEventListener("selectionchange", onSelectionChange);
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      if (timer !== null) window.clearTimeout(timer);
      document.removeEventListener("mouseup", onMouseUp);
      document.removeEventListener("keyup", onKeyUp);
      document.removeEventListener("selectionchange", onSelectionChange);
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, [captured, dismiss, readBrowserSelection]);

  if (!captured) return null;

  const activeSurface =
    selection && (!cue || selection.cueIndex === cue.index)
      ? selection.kind === "phrase"
        ? selection.phrase.surface
        : selection.surface
      : null;

  const canMakePhrase =
    (captured.zone === "subtitle" || captured.zone === "reading") &&
    Boolean(cue && cue.text.includes(captured.text));

  const canQuickBookmarkInChat =
    captured.zone === "ai-chat" &&
    captured.text.length <= 60 &&
    !captured.text.includes("\n");

  const openBookmarkForm = () => {
    const raw = captured.text
      .replace(/^[「『"“'‘（(【\s]+|[」』"”'’）)】\s]+$/g, "")
      .trim() || captured.text;
    const matchedPhrase = cue?.phrases.find((p) => p.surface === raw);
    const tokenReading = inferReadingFromCueTokens(cue, raw);
    const sKey = sessionKeyOf({ sessionId, title });
    let wordMeaning = "";
    let wordReading = "";
    if (selection?.kind === "word" && selection.surface === raw) {
      const cKey = wordCacheKey(
        sKey,
        selection.cueIndex,
        selection.surface,
        selection.charStart,
      );
      const cached = wordCache[cKey];
      wordMeaning = cached?.context_meaning_zh ?? cached?.dict_meanings[0] ?? "";
      wordReading = cached?.reading ?? "";
    }

    setBmSurface(raw);
    setBmReading(matchedPhrase?.reading || wordReading || tokenReading);
    setBmMeaning(matchedPhrase?.meaning_zh || wordMeaning);
    setBmNote(matchedPhrase?.note || "");
    setCanon(null);
    setCanonLoading(true);
    setMode("bookmark");

    void echoApi
      .getCanonicalForm(raw, language, matchedPhrase?.note)
      .then((res) => {
        setCanon(res);
        if (res.is_variant && res.canonical && res.canonical !== raw) {
          setBmSurface(res.canonical);
          if (res.canonical_reading) setBmReading(res.canonical_reading);
        } else if (res.surface_reading && !matchedPhrase?.reading && !wordReading) {
          setBmReading(res.surface_reading);
        }
        if (res.dict_meanings?.length && !matchedPhrase?.meaning_zh && !wordMeaning) {
          setBmMeaning(res.dict_meanings[0]);
        }
        if (res.common_forms_note && !matchedPhrase?.note) {
          setBmNote(res.common_forms_note);
        }
      })
      .catch(() => {
        // Fallback silently to prefilled values
      })
      .finally(() => setCanonLoading(false));
  };

  const openPhraseForm = () => {
    const raw = captured.text;
    const tokenReading = isJa ? inferReadingFromCueTokens(cue, raw) : "";
    setPhraseReading(tokenReading);
    setPhraseMeaning("");
    setPhraseNote("");
    setMode("phrase");

    if (isJa && !tokenReading) {
      void echoApi
        .getCanonicalForm(raw, language)
        .then((res) => {
          if (res.surface_reading) {
            setPhraseReading((prev) => prev || res.surface_reading);
          }
        })
        .catch(() => {});
    }
  };

  const openClipNoteForm = () => {
    const raw = captured.text;
    const singleLine = raw.replace(/\s+/g, " ").trim();
    const defaultTitle =
      activeSurface ||
      singleLine.slice(0, 18) ||
      (cue ? cue.text.slice(0, 18) : "学习笔记");
    setClipTitle(defaultTitle);
    setClipText(raw);
    setMode("clip-note");

    void echoApi
      .listKnowledgeNotes(language)
      .then((list) => setRecentNotes(list.slice(0, 6)))
      .catch(() => setRecentNotes([]));
  };

  const handlePinToActiveCard = async () => {
    if (!selection || pinning) return;
    setPinning(true);
    try {
      const sKey = sessionKeyOf({ sessionId, title });
      let targetSurface = "";
      let reading = "";
      let meaning = "";
      let contextSurface = "";
      let baseNote = "";

      if (selection.kind === "phrase") {
        const phrase = selection.phrase;
        const directBm = bookmarks[bookmarkKey(language, phrase.surface)];
        let resolved = phrase.surface;
        let canonRes: CanonicalFormResponse | null = null;
        try {
          canonRes = await echoApi.getCanonicalForm(
            phrase.surface,
            language,
            phrase.note,
          );
          if (canonRes.is_variant && canonRes.canonical) {
            resolved = canonRes.canonical;
          }
        } catch {
          // ignore network error
        }
        const canonBm = bookmarks[bookmarkKey(language, resolved)];
        const existing = canonBm || directBm;
        targetSurface = existing ? existing.surface : resolved;
        reading =
          existing?.reading ||
          (targetSurface !== phrase.surface
            ? canonRes?.canonical_reading || phrase.reading
            : phrase.reading);
        meaning =
          existing?.meaning ||
          phrase.meaning_zh ||
          canonRes?.dict_meanings?.[0] ||
          "";
        contextSurface =
          targetSurface !== phrase.surface ? phrase.surface : "";
        baseNote = existing
          ? ""
          : [phrase.note, canonRes?.common_forms_note]
              .map((x) => (x ?? "").trim())
              .filter(Boolean)
              .join("\n");
      } else {
        const cKey = wordCacheKey(
          sKey,
          selection.cueIndex,
          selection.surface,
          selection.charStart,
        );
        const lookup = wordCache[cKey];
        const lemma = lookup?.lemma?.trim() || selection.surface;
        const existing =
          bookmarks[bookmarkKey(language, lemma)] ||
          bookmarks[bookmarkKey(language, selection.surface)];
        targetSurface = existing ? existing.surface : lemma;
        reading = existing?.reading || lookup?.reading || "";
        meaning =
          existing?.meaning ||
          lookup?.context_meaning_zh ||
          lookup?.dict_meanings[0] ||
          "";
        contextSurface =
          targetSurface !== selection.surface ? selection.surface : "";
        baseNote = existing
          ? ""
          : [
              lookup?.context_note ?? "",
              contextSurface ? `剧中变形：${contextSurface}` : "",
            ]
              .map((x) => x.trim())
              .filter(Boolean)
              .join("\n");
      }

      await upsertBookmark({
        language,
        surface: targetSurface,
        reading,
        meaning,
        cue_text: cue?.text ?? "",
        context_surface: contextSurface,
        usage_note: baseNote || undefined,
        append_note: captured.text.trim(),
      });
      toast.success(`已将选中内容附注到词卡「${targetSurface}」`);
      dismiss(true);
    } finally {
      setPinning(false);
    }
  };

  const handleSaveBookmark = async () => {
    const surface = bmSurface.trim();
    if (!surface || bmSaving) return;
    setBmSaving(true);
    try {
      const normalizedReading = isJa
        ? normalizeReadingInput(bmReading)
        : bmReading.trim();
      const saved = await upsertBookmark({
        language,
        surface,
        reading: normalizedReading,
        meaning: bmMeaning.trim(),
        cue_text: cue?.text ?? "",
        context_surface: surface !== captured.text ? captured.text : "",
        usage_note: bmNote.trim(),
      });
      toast.success(`已加入收藏「${saved?.surface ?? surface}」`);
      dismiss(true);
    } finally {
      setBmSaving(false);
    }
  };

  const handleSavePhrase = () => {
    if (!cue) return;
    const raw = captured.text;
    const start = cue.text.indexOf(raw);
    if (start < 0) return;
    const end = start + raw.length;
    const newPhrase: PhraseChunk = {
      surface: raw,
      char_start: start,
      char_end: end,
      reading: isJa ? normalizeReadingInput(phraseReading) : phraseReading.trim(),
      meaning_zh: phraseMeaning.trim(),
      note: phraseNote.trim(),
    };
    const nextPhrases = [
      ...cue.phrases.filter((p) => {
        if (p.surface === newPhrase.surface) return false;
        const overlaps =
          p.char_start < newPhrase.char_end &&
          newPhrase.char_start < p.char_end;
        return !overlaps;
      }),
      newPhrase,
    ].sort((a, b) => a.char_start - b.char_start);
    void directUpdateCue(
      cue.index,
      { phrases: nextPhrases, source_label: "manual_phrase" },
      { successMessage: "已添加短语划线" },
    );
    dismiss(true);
  };

  const handleSaveClipNote = async () => {
    const noteTitle = clipTitle.trim();
    const summary = clipText.trim();
    if (!noteTitle || !summary || clipSaving) return;
    setClipSaving(true);
    try {
      await echoApi.saveKnowledgeNote({
        language,
        title: noteTitle,
        summary,
        cue_text: cue?.text ?? "",
        cue_translation: cue?.translation ?? "",
        source_title: title,
        append: true,
      });
      toast.success(`已摘录进笔记「${noteTitle}」`);
      dismiss(true);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存笔记失败");
    } finally {
      setClipSaving(false);
    }
  };

  // Compute safe fixed viewport position
  const vw = typeof window !== "undefined" ? window.innerWidth : 1200;
  const vh = typeof window !== "undefined" ? window.innerHeight : 800;
  const anchorCenterX = captured.rect.left + captured.rect.width / 2;

  const isExpanded = mode !== "bar";
  const panelWidth = isExpanded ? 320 : 280;
  const clampedCenterX = Math.min(
    vw - panelWidth / 2 - 12,
    Math.max(panelWidth / 2 + 12, anchorCenterX),
  );

  const placeBelow = isExpanded
    ? captured.rect.bottom + 310 <= vh || captured.rect.top < 260
    : captured.rect.top < 64;

  const topPos = placeBelow
    ? Math.min(vh - (isExpanded ? 320 : 52), captured.rect.bottom + 8)
    : Math.max(12, captured.rect.top - 8);

  const existingNoteMatch = recentNotes.some(
    (n) => n.title.trim() === clipTitle.trim(),
  );

  return (
    <div
      ref={barRef}
      data-floating-selection-bar="true"
      style={{
        position: "fixed",
        left: `${clampedCenterX}px`,
        top: `${topPos}px`,
        transform: placeBelow ? "translate(-50%, 0)" : "translate(-50%, -100%)",
      }}
      className="z-50 animate-fade-in"
      onPointerDown={(e) => e.stopPropagation()}
    >
      {mode === "bar" ? (
        <div className="flex items-center gap-0.5 rounded-full border bg-popover/95 px-1.5 py-1 text-xs shadow-elevated backdrop-blur-sm">
          {captured.zone === "ai-chat" ? (
            <>
              {activeSurface && (
                <button
                  type="button"
                  disabled={pinning}
                  onClick={() => void handlePinToActiveCard()}
                  className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11px] font-medium text-foreground transition-smooth hover:bg-secondary disabled:opacity-50"
                >
                  {pinning ? (
                    <Loader2 className="size-3 animate-spin text-primary" />
                  ) : (
                    <Pin className="size-3 text-primary" />
                  )}
                  <span>附注到当前词卡</span>
                </button>
              )}
              <button
                type="button"
                onClick={openClipNoteForm}
                className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11px] font-medium text-foreground transition-smooth hover:bg-secondary"
              >
                <NotebookPen className="size-3 text-primary" />
                <span>摘录进笔记</span>
              </button>
              {canQuickBookmarkInChat && (
                <button
                  type="button"
                  onClick={openBookmarkForm}
                  className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11px] font-medium text-foreground transition-smooth hover:bg-secondary"
                >
                  <Bookmark className="size-3 text-primary" />
                  <span>收藏此词</span>
                </button>
              )}
            </>
          ) : (
            <>
              <button
                type="button"
                onClick={openBookmarkForm}
                className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11px] font-medium text-foreground transition-smooth hover:bg-secondary"
              >
                <Bookmark className="size-3 text-primary" />
                <span>加入收藏</span>
              </button>
              {canMakePhrase && (
                <button
                  type="button"
                  onClick={openPhraseForm}
                  className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11px] font-medium text-foreground transition-smooth hover:bg-secondary"
                >
                  <Highlighter className="size-3 text-primary" />
                  <span>划为短语</span>
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  prefillAskInput(captured.text);
                  dismiss(true);
                }}
                className="inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-[11px] font-medium text-foreground transition-smooth hover:bg-secondary"
              >
                <MessageCircle className="size-3 text-primary" />
                <span>追问</span>
              </button>
            </>
          )}
        </div>
      ) : mode === "bookmark" ? (
        <form
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Escape") {
              e.preventDefault();
              dismiss(false);
            }
          }}
          onSubmit={(e) => {
            e.preventDefault();
            void handleSaveBookmark();
          }}
          className="w-[320px] space-y-2 rounded-lg border bg-popover p-3 text-xs shadow-elevated"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-medium text-foreground">
              加入生词收藏
              {canonLoading && (
                <Loader2 className="ml-1.5 inline size-3 animate-spin text-muted-foreground" />
              )}
            </span>
            <button
              type="button"
              onClick={() => dismiss(false)}
              className="rounded p-0.5 text-muted-foreground hover:bg-secondary hover:text-foreground"
              aria-label="关闭"
            >
              <X className="size-3.5" />
            </button>
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between gap-1 text-[10px] text-muted-foreground">
              <span>词条</span>
              {canon?.is_variant &&
                canon.canonical &&
                canon.canonical !== captured.text && (
                  <button
                    type="button"
                    onClick={() => {
                      const nextIsCanon = bmSurface !== canon.canonical;
                      setBmSurface(
                        nextIsCanon ? canon.canonical : captured.text,
                      );
                      if (nextIsCanon && canon.canonical_reading) {
                        setBmReading(canon.canonical_reading);
                      } else if (!nextIsCanon && canon.surface_reading) {
                        setBmReading(canon.surface_reading);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-full border border-primary/35 bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary hover:bg-primary/15"
                  >
                    <RefreshCw className="size-2.5" />
                    <span>
                      {bmSurface === canon.canonical
                        ? `切回原词「${captured.text}」`
                        : `收原型「${canon.canonical}」`}
                    </span>
                  </button>
                )}
            </div>
            <input
              type="text"
              autoFocus
              value={bmSurface}
              onChange={(e) => setBmSurface(e.target.value)}
              placeholder="词条表面形式或原型"
              className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-0.5 block text-[10px] text-muted-foreground">
              读音{isJa ? "（支持罗马音）" : ""}
            </label>
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                value={bmReading}
                onChange={(e) => setBmReading(e.target.value)}
                placeholder={isJa ? "假名或罗马音" : "音标（可选）"}
                className="h-7 min-w-0 flex-1 rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
              />
              {isJa &&
                /[a-z]/i.test(bmReading) &&
                normalizeReadingInput(bmReading) && (
                  <span lang="ja" className="shrink-0 text-xs text-primary">
                    {normalizeReadingInput(bmReading)}
                  </span>
                )}
            </div>
          </div>

          <div>
            <label className="mb-0.5 block text-[10px] text-muted-foreground">
              释义
            </label>
            <input
              type="text"
              value={bmMeaning}
              onChange={(e) => setBmMeaning(e.target.value)}
              placeholder="中文释义"
              className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-0.5 block text-[10px] text-muted-foreground">
              用法附注
            </label>
            <input
              type="text"
              value={bmNote}
              onChange={(e) => setBmNote(e.target.value)}
              placeholder="常见形态、搭配或语法附注（可选）"
              className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
            />
          </div>

          <div className="flex items-center justify-end gap-1.5 pt-1">
            <button
              type="button"
              onClick={() => dismiss(false)}
              className="h-7 rounded px-2.5 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={!bmSurface.trim() || bmSaving}
              className="inline-flex h-7 items-center gap-1 rounded bg-primary px-3 text-[11px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-40"
            >
              <Check className="size-3" />
              <span>保存</span>
            </button>
          </div>
        </form>
      ) : mode === "phrase" ? (
        <form
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Escape") {
              e.preventDefault();
              dismiss(false);
            }
          }}
          onSubmit={(e) => {
            e.preventDefault();
            handleSavePhrase();
          }}
          className="w-[300px] space-y-2 rounded-lg border bg-popover p-3 text-xs shadow-elevated"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="truncate font-medium text-foreground">
              划为短语「{captured.text}」
            </span>
            <button
              type="button"
              onClick={() => dismiss(false)}
              className="rounded p-0.5 text-muted-foreground hover:bg-secondary hover:text-foreground"
              aria-label="关闭"
            >
              <X className="size-3.5" />
            </button>
          </div>

          <div>
            <label className="mb-0.5 block text-[10px] text-muted-foreground">
              中文释义
            </label>
            <input
              type="text"
              autoFocus
              value={phraseMeaning}
              onChange={(e) => setPhraseMeaning(e.target.value)}
              placeholder="输入中文释义"
              className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-0.5 block text-[10px] text-muted-foreground">
              用法备注（可选）
            </label>
            <input
              type="text"
              value={phraseNote}
              onChange={(e) => setPhraseNote(e.target.value)}
              placeholder="用法说明或原型提示（可选）"
              className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
            />
          </div>

          {isJa && phraseReading && (
            <p className="text-[10px] text-muted-foreground">
              自动注音：<span lang="ja">{phraseReading}</span>
            </p>
          )}

          <div className="flex items-center justify-end gap-1.5 pt-1">
            <button
              type="button"
              onClick={() => dismiss(false)}
              className="h-7 rounded px-2.5 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground"
            >
              取消
            </button>
            <button
              type="submit"
              className="inline-flex h-7 items-center gap-1 rounded bg-primary px-3 text-[11px] font-medium text-primary-foreground hover:opacity-90"
            >
              <Check className="size-3" />
              <span>保存短语</span>
            </button>
          </div>
        </form>
      ) : (
        <form
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Escape") {
              e.preventDefault();
              dismiss(false);
            }
          }}
          onSubmit={(e) => {
            e.preventDefault();
            void handleSaveClipNote();
          }}
          className="w-[330px] space-y-2 rounded-lg border bg-popover p-3 text-xs shadow-elevated"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-medium text-foreground">摘录进知识笔记</span>
            <button
              type="button"
              onClick={() => dismiss(false)}
              className="rounded p-0.5 text-muted-foreground hover:bg-secondary hover:text-foreground"
              aria-label="关闭"
            >
              <X className="size-3.5" />
            </button>
          </div>

          <div>
            <div className="mb-0.5 flex items-center justify-between text-[10px] text-muted-foreground">
              <span>笔记标题</span>
              {existingNoteMatch && (
                <span className="text-primary">追加到已有笔记</span>
              )}
            </div>
            <input
              type="text"
              value={clipTitle}
              onChange={(e) => setClipTitle(e.target.value)}
              placeholder="输入笔记标题"
              className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
            />
          </div>

          {recentNotes.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              {recentNotes.map((n) => (
                <button
                  key={n.note_id}
                  type="button"
                  onClick={() => setClipTitle(n.title)}
                  className={cn(
                    "max-w-[140px] truncate rounded-full border px-2 py-0.5 text-[10px] transition-smooth",
                    clipTitle.trim() === n.title.trim()
                      ? "border-primary/50 bg-primary/10 text-primary"
                      : "bg-secondary/60 text-muted-foreground hover:text-foreground",
                  )}
                  title={`追加到「${n.title}」`}
                >
                  {n.title}
                </button>
              ))}
            </div>
          )}

          <div>
            <label className="mb-0.5 block text-[10px] text-muted-foreground">
              摘录内容（仅保存需要记忆的部分）
            </label>
            <textarea
              rows={4}
              value={clipText}
              onChange={(e) => setClipText(e.target.value)}
              className="w-full resize-y rounded border bg-background px-2 py-1.5 text-xs leading-relaxed text-foreground focus:border-ring/70 focus:outline-none"
            />
          </div>

          <div className="flex items-center justify-end gap-1.5 pt-1">
            <button
              type="button"
              onClick={() => dismiss(false)}
              className="h-7 rounded px-2.5 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={!clipTitle.trim() || !clipText.trim() || clipSaving}
              className="inline-flex h-7 items-center gap-1 rounded bg-primary px-3 text-[11px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-40"
            >
              <Check className="size-3" />
              <span>{existingNoteMatch ? "追加保存" : "保存笔记"}</span>
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
