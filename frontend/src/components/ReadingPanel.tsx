import { echoApi } from "@/lib/api";
import { normalizeReadingInput } from "@/lib/romaji";
import { speak } from "@/lib/speech";
import { cn } from "@/lib/utils";
import {
  bookmarkKey,
  sessionKeyOf,
  useSession,
  wordCacheKey,
} from "@/store/useSession";
import type { BookmarkItem, CanonicalFormResponse, Language } from "@/types/echo";
import {
  Bookmark,
  BookmarkCheck,
  Check,
  Loader2,
  MessageCircle,
  Pencil,
  Trash2,
  Volume2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { ToolButton } from "./ToolButton";

function mergeUsageNotes(primary?: string, secondary?: string): string {
  const a = (primary ?? "").trim();
  const b = (secondary ?? "").trim();
  if (!a) return b;
  if (!b) return a;
  if (a === b || a.includes(b)) return a;
  if (b.includes(a)) return b;
  return `${a}\n${b}`;
}

function SavedCardNoteBlock({
  bookmark,
  language,
  onSaveNote,
}: {
  bookmark: BookmarkItem | undefined;
  language: Language;
  onSaveNote: (surface: string, nextNote: string) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setEditing(false);
  }, [bookmark?.key]);

  if (!bookmark) return null;
  if (!bookmark.usage_note && !editing) return null;

  return (
    <div
      className="mt-4 rounded-md border border-border/70 bg-secondary/30 px-3 py-2.5 text-xs"
      data-ocid="reading.saved_note.card"
    >
      <div className="mb-1 flex items-center justify-between gap-2">
        <span className="text-[11px] font-medium text-muted-foreground">
          已存词卡附注（{bookmark.surface}）
        </span>
        {!editing && (
          <button
            type="button"
            onClick={() => {
              setDraft(bookmark.usage_note ?? "");
              setEditing(true);
            }}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
            title="编辑词卡附注"
          >
            <Pencil className="size-3" />
            <span>编辑</span>
          </button>
        )}
      </div>

      {editing ? (
        <form
          onPointerDown={(e) => e.stopPropagation()}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Escape") {
              e.preventDefault();
              setEditing(false);
            }
          }}
          onSubmit={(e) => {
            e.preventDefault();
            setSaving(true);
            void onSaveNote(bookmark.surface, draft.trim()).finally(() => {
              setSaving(false);
              setEditing(false);
            });
          }}
          className="space-y-2"
        >
          <textarea
            lang={language}
            rows={3}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="补充常见变形、搭配或 AI 重点…"
            className="w-full resize-y rounded border bg-background px-2 py-1.5 text-xs leading-relaxed text-foreground focus:border-ring/70 focus:outline-none"
          />
          <div className="flex items-center justify-end gap-1.5">
            <button
              type="button"
              onClick={() => setEditing(false)}
              className="inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground"
            >
              <X className="size-3" />
              <span>取消</span>
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex h-6 items-center gap-1 rounded bg-primary px-2.5 text-[11px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              <Check className="size-3" />
              <span>保存</span>
            </button>
          </div>
        </form>
      ) : (
        <p
          lang={language}
          className="whitespace-pre-wrap leading-relaxed text-foreground/90"
        >
          {bookmark.usage_note}
        </p>
      )}
    </div>
  );
}

export function ReadingPanel() {
  const selection = useSession((s) => s.selection);
  const data = useSession((s) => s.data);
  const bookmarks = useSession((s) => s.bookmarks);
  const rate = useSession((s) => s.rate);
  const wordCache = useSession((s) => s.wordCache);
  const wordOfflineMap = useSession((s) => s.wordOfflineMap);
  const wordLoadingKey = useSession((s) => s.wordLoadingKey);
  const wordContextLoadingKey = useSession((s) => s.wordContextLoadingKey);
  const sessionId = useSession((s) => s.sessionId);
  const title = useSession((s) => s.title);
  const showTranslation = useSession((s) => s.showTranslation);
  const upsertBookmark = useSession((s) => s.upsertBookmark);
  const removeBookmarkByKey = useSession((s) => s.removeBookmarkByKey);
  const prefillAskInput = useSession((s) => s.prefillAskInput);
  const directUpdateCue = useSession((s) => s.directUpdateCue);
  const clearSelection = useSession((s) => s.clearSelection);

  const [editingPhrase, setEditingPhrase] = useState(false);
  const [editReading, setEditReading] = useState("");
  const [editMeaning, setEditMeaning] = useState("");
  const [editNote, setEditNote] = useState("");

  const [canon, setCanon] = useState<CanonicalFormResponse | null>(null);
  const [preferCanonical, setPreferCanonical] = useState(true);

  const language = data.language;
  const phraseSurface = selection?.kind === "phrase" ? selection.phrase.surface : "";
  const phraseNote = selection?.kind === "phrase" ? selection.phrase.note : "";
  const phraseSelectionKey =
    selection?.kind === "phrase"
      ? `${selection.cueIndex}:${selection.phraseIndex}:${selection.phrase.surface}`
      : "";

  useEffect(() => {
    setEditingPhrase(false);
    setPreferCanonical(true);
  }, [phraseSelectionKey]);

  useEffect(() => {
    if (!phraseSurface) {
      setCanon(null);
      return;
    }
    let cancelled = false;
    setCanon(null);
    echoApi
      .getCanonicalForm(phraseSurface, language, phraseNote)
      .then((res) => {
        if (!cancelled) setCanon(res);
      })
      .catch(() => {
        if (!cancelled) setCanon(null);
      });
    return () => {
      cancelled = true;
    };
  }, [phraseSurface, language, phraseNote]);

  if (!selection) {
    return (
      <section
        className="flex h-full items-center justify-center bg-card px-6 text-center text-xs text-muted-foreground"
        data-ocid="reading.empty_state"
      >
        未选中词句
      </section>
    );
  }

  const cue =
    data.cues.find((c) => c.index === selection.cueIndex) ??
    data.cues[selection.cueIndex];
  const cueText = cue?.text ?? "";

  const handleSaveCardNote = async (surface: string, nextNote: string) => {
    await upsertBookmark({
      language,
      surface,
      usage_note: nextNote,
      replace_usage_note: true,
    });
    toast.success("已更新词卡附注");
  };

  if (selection.kind === "phrase") {
    const { phrase, phraseIndex } = selection;
    const hasVariant = Boolean(
      canon?.is_variant && canon.canonical && canon.canonical !== phrase.surface,
    );
    const canonicalTarget = hasVariant ? canon!.canonical : phrase.surface;
    const canonicalReading =
      preferCanonical && hasVariant
        ? canon!.canonical_reading || phrase.reading
        : phrase.reading;
    const targetSurface = preferCanonical ? canonicalTarget : phrase.surface;

    const existingBm =
      bookmarks[bookmarkKey(language, targetSurface)] ||
      bookmarks[bookmarkKey(language, canonicalTarget)] ||
      bookmarks[bookmarkKey(language, phrase.surface)];
    const marked = Boolean(existingBm);

    const sortedBefore = cue
      ? cue.phrases
          .slice()
          .sort((a, b) => a.char_start - b.char_start)
          .findIndex(
            (p) =>
              p.char_start === phrase.char_start && p.surface === phrase.surface,
          )
      : phraseIndex;
    const order = sortedBefore >= 0 ? sortedBefore : phraseIndex;
    const markerCls = `chunk-phrase marker-${(order % 4) + 1} !cursor-default`;
    const at = cueText.indexOf(phrase.surface);

    const handlePhraseBookmark = () => {
      if (existingBm) {
        void removeBookmarkByKey(existingBm.key);
        return;
      }
      const combinedNote = mergeUsageNotes(
        phrase.note,
        canon?.common_forms_note,
      );
      void upsertBookmark({
        language,
        surface: targetSurface,
        reading: canonicalReading,
        meaning: phrase.meaning_zh || canon?.dict_meanings?.[0] || "",
        cue_text: cueText,
        context_surface:
          targetSurface !== phrase.surface ? phrase.surface : "",
        usage_note: combinedNote,
      }).then((saved) => {
        if (saved) {
          toast.success(`已加入收藏「${saved.surface}」`);
        }
      });
    };

    return (
      <section
        data-selection-zone="reading"
        className="flex h-full min-h-0 flex-col overflow-y-auto scrollbar-thin bg-card px-5 py-4"
        aria-label="精读解析"
        data-ocid="reading.panel"
      >
        <div
          key={`phrase-${selection.cueIndex}-${phraseIndex}`}
          className="animate-fade-in"
        >
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2 text-[11px] tracking-widest text-muted-foreground">
                <span>短语块</span>
              </div>
              <h3
                lang={language}
                className="mt-1 font-display text-2xl leading-snug text-foreground"
                data-ocid="reading.surface"
              >
                <span className={markerCls}>{phrase.surface}</span>
              </h3>
              {phrase.reading && phrase.reading !== phrase.surface && (
                <p
                  className="mt-1 font-mono text-xs text-muted-foreground"
                  data-ocid="reading.phonetic"
                >
                  <span lang={language} className="font-body">
                    {phrase.reading}
                  </span>
                </p>
              )}
              {hasVariant && canon && (
                <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs">
                  <span className="text-muted-foreground">
                    原型：
                    <span lang={language} className="font-medium text-foreground">
                      {canon.canonical}
                    </span>
                    {canon.canonical_reading &&
                      canon.canonical_reading !== canon.canonical && (
                        <span className="ml-0.5 text-muted-foreground">
                          （{canon.canonical_reading}）
                        </span>
                      )}
                  </span>
                  <button
                    type="button"
                    onClick={() => setPreferCanonical((v) => !v)}
                    className={cn(
                      "rounded-full border px-2 py-0.5 text-[10px] transition-smooth",
                      preferCanonical
                        ? "border-primary/40 bg-primary/10 text-primary"
                        : "border-border bg-secondary/60 text-muted-foreground hover:text-foreground",
                    )}
                    title="点击切换收藏为词典原型或剧中原词"
                  >
                    {preferCanonical ? "收原型" : "收原词"}
                  </button>
                </div>
              )}
            </div>

            <ToolButton
              label="朗读短语"
              onClick={() => void speak(phrase.surface, language, rate)}
              ocid="reading.speak.button"
            >
              <Volume2 className="size-4" />
            </ToolButton>
            <ToolButton
              label={
                marked
                  ? `取消收藏「${existingBm?.surface}」`
                  : `收藏「${targetSurface}」`
              }
              pressed={marked}
              onClick={handlePhraseBookmark}
              ocid="reading.mark.toggle"
              className={cn(
                marked && "text-accent hover:bg-muted hover:text-accent",
              )}
            >
              {marked ? (
                <BookmarkCheck className="size-4" />
              ) : (
                <Bookmark className="size-4" />
              )}
            </ToolButton>
          </div>

          {editingPhrase ? (
            <form
              className="mt-4 space-y-2 rounded-md border bg-background/70 p-2.5"
              onPointerDown={(e) => e.stopPropagation()}
              onKeyDown={(e) => {
                e.stopPropagation();
                if (e.key === "Escape") {
                  e.preventDefault();
                  setEditingPhrase(false);
                }
              }}
              onSubmit={(e) => {
                e.preventDefault();
                if (!cue) return;
                const nextReading =
                  language === "ja"
                    ? normalizeReadingInput(editReading)
                    : editReading.trim();
                const nextPhrases = cue.phrases.map((p, idx) =>
                  idx === phraseIndex ||
                  (p.surface === phrase.surface &&
                    p.char_start === phrase.char_start)
                    ? {
                        ...p,
                        reading: nextReading,
                        meaning_zh: editMeaning.trim(),
                        note: editNote.trim(),
                      }
                    : p,
                );
                setEditingPhrase(false);
                void directUpdateCue(
                  cue.index,
                  { phrases: nextPhrases, source_label: "manual_phrase_edit" },
                  { successMessage: "已更新短语释义" },
                );
              }}
            >
              {language === "ja" && (
                <div>
                  <label className="mb-0.5 block text-[10px] text-muted-foreground">
                    读音（支持罗马音）
                  </label>
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={editReading}
                      onChange={(e) => setEditReading(e.target.value)}
                      placeholder="假名读音"
                      className="h-7 min-w-0 flex-1 rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
                    />
                    {/[a-z]/i.test(editReading) &&
                      normalizeReadingInput(editReading) && (
                        <span lang="ja" className="shrink-0 text-xs text-primary">
                          {normalizeReadingInput(editReading)}
                        </span>
                      )}
                  </div>
                </div>
              )}
              <div>
                <label className="mb-0.5 block text-[10px] text-muted-foreground">
                  中文释义
                </label>
                <input
                  type="text"
                  value={editMeaning}
                  onChange={(e) => setEditMeaning(e.target.value)}
                  placeholder="输入中文释义"
                  className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
                />
              </div>
              <div>
                <label className="mb-0.5 block text-[10px] text-muted-foreground">
                  用法备注
                </label>
                <input
                  type="text"
                  value={editNote}
                  onChange={(e) => setEditNote(e.target.value)}
                  placeholder="用法或语法备注（可选）"
                  className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
                />
              </div>
              <div className="flex items-center justify-end gap-1.5 pt-1">
                <button
                  type="button"
                  onClick={() => setEditingPhrase(false)}
                  className="inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground"
                >
                  <X className="size-3" />
                  <span>取消</span>
                </button>
                <button
                  type="submit"
                  className="inline-flex h-6 items-center gap-1 rounded bg-primary px-2.5 text-[11px] font-medium text-primary-foreground hover:opacity-90"
                >
                  <Check className="size-3" />
                  <span>保存</span>
                </button>
              </div>
            </form>
          ) : (
            <>
              <p
                className="mt-4 text-sm leading-relaxed text-foreground"
                data-ocid="reading.meaning"
              >
                {phrase.meaning_zh}
              </p>

              {(phrase.note || canon?.common_forms_note) && (
                <dl className="mt-4 seam-t seam-b text-xs">
                  {phrase.note && (
                    <div className="flex gap-4 py-2.5">
                      <dt className="w-16 shrink-0 text-muted-foreground">用法</dt>
                      <dd className="min-w-0 flex-1 leading-relaxed text-foreground/90">
                        {phrase.note}
                      </dd>
                    </div>
                  )}
                  {canon?.common_forms_note &&
                    canon.common_forms_note !== phrase.note && (
                      <div className="flex gap-4 border-t border-border/50 py-2.5">
                        <dt className="w-16 shrink-0 text-muted-foreground">
                          常见形态
                        </dt>
                        <dd className="min-w-0 flex-1 leading-relaxed text-foreground/85">
                          {canon.common_forms_note}
                        </dd>
                      </div>
                    )}
                </dl>
              )}
            </>
          )}

          <SavedCardNoteBlock
            bookmark={existingBm}
            language={language}
            onSaveNote={handleSaveCardNote}
          />

          {cue && (
            <div className="mt-4 flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <p
                  lang={language}
                  className="font-display text-[15px] leading-relaxed text-foreground"
                >
                  {at >= 0 ? (
                    <>
                      {cueText.slice(0, at)}
                      <span className={markerCls}>{phrase.surface}</span>
                      {cueText.slice(at + phrase.surface.length)}
                    </>
                  ) : (
                    cueText
                  )}
                </p>
                {showTranslation && cue.translation && (
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    {cue.translation}
                  </p>
                )}
              </div>
              <ToolButton
                label="朗读原句"
                onClick={() => void speak(cue.text, language, rate)}
                ocid="reading.example_speak.button"
              >
                <Volume2 className="size-3.5" />
              </ToolButton>
            </div>
          )}

          <div className="mt-4 flex flex-wrap items-center gap-1 pt-1">
            <button
              type="button"
              data-ocid="reading.ask_ai.button"
              onClick={() => prefillAskInput(phrase.surface)}
              className="inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
            >
              <MessageCircle className="size-3.5 text-primary" />
              <span>向 AI 追问此短语</span>
            </button>

            {cue && (
              <>
                <button
                  type="button"
                  data-ocid="reading.edit_phrase.button"
                  onClick={() => {
                    setEditReading(phrase.reading ?? "");
                    setEditMeaning(phrase.meaning_zh ?? "");
                    setEditNote(phrase.note ?? "");
                    setEditingPhrase((v) => !v);
                  }}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                >
                  <Pencil className="size-3" />
                  <span>编辑释义</span>
                </button>

                <button
                  type="button"
                  data-ocid="reading.remove_phrase.button"
                  onClick={() => {
                    const nextPhrases = cue.phrases.filter(
                      (p, idx) =>
                        idx !== phraseIndex &&
                        !(
                          p.surface === phrase.surface &&
                          p.char_start === phrase.char_start
                        ),
                    );
                    clearSelection();
                    void directUpdateCue(
                      cue.index,
                      {
                        phrases: nextPhrases,
                        source_label: "manual_phrase_remove",
                      },
                      { successMessage: "已取消短语划线" },
                    );
                  }}
                  className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-destructive"
                >
                  <Trash2 className="size-3" />
                  <span>取消划线</span>
                </button>
              </>
            )}
          </div>
        </div>
      </section>
    );
  }

  // Word selection state (kind === "word")
  const sKey = sessionKeyOf({ sessionId, title });
  const cKey = wordCacheKey(
    sKey,
    selection.cueIndex,
    selection.surface,
    selection.charStart,
  );
  const lookup = wordCache[cKey];
  const loading = wordLoadingKey === cKey && !lookup;
  const contextLoading = wordContextLoadingKey === cKey;
  const isOffline = Boolean(wordOfflineMap[cKey]);

  const lemma = lookup?.lemma?.trim() || selection.surface;
  const hasLemma = Boolean(lemma && lemma !== selection.surface);
  const existingBm =
    bookmarks[bookmarkKey(language, lemma)] ||
    bookmarks[bookmarkKey(language, selection.surface)];
  const marked = Boolean(existingBm);
  const effectiveMeaning =
    lookup?.context_meaning_zh ?? lookup?.dict_meanings[0] ?? "";

  const handleWordBookmark = () => {
    if (existingBm) {
      void removeBookmarkByKey(existingBm.key);
      return;
    }
    const usageNote = [
      lookup?.context_note ?? "",
      hasLemma ? `剧中变形：${selection.surface}` : "",
    ]
      .map((x) => x.trim())
      .filter(Boolean)
      .join("\n");

    void upsertBookmark({
      language,
      surface: lemma,
      reading: lookup?.reading ?? "",
      meaning: effectiveMeaning,
      cue_text: cueText,
      context_surface: hasLemma ? selection.surface : "",
      usage_note: usageNote,
    }).then((saved) => {
      if (saved) {
        toast.success(`已加入收藏「${saved.surface}」`);
      }
    });
  };

  return (
    <section
      data-selection-zone="reading"
      className="flex h-full min-h-0 flex-col overflow-y-auto scrollbar-thin bg-card px-5 py-4"
      aria-label="单字即查"
      data-ocid="reading.panel"
    >
      <div
        key={`word-${selection.cueIndex}-${selection.charStart}`}
        className="animate-fade-in"
      >
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 text-[11px] tracking-widest text-muted-foreground">
              <span>词</span>
              {lookup?.pos && (
                <>
                  <span aria-hidden>·</span>
                  <span className="tracking-normal">{lookup.pos}</span>
                </>
              )}
              {hasLemma && (
                <span className="rounded-full border border-primary/35 bg-primary/10 px-2 py-0.5 text-[10px] tracking-normal text-primary">
                  收藏原型「{lemma}」
                </span>
              )}
            </div>

            <div className="mt-1 flex flex-wrap items-baseline gap-2.5">
              <h3
                lang={language}
                className="font-display text-2xl leading-snug text-foreground"
                data-ocid="reading.surface"
              >
                {selection.surface}
              </h3>
              {hasLemma && (
                <span className="font-mono text-xs text-muted-foreground">
                  {lemma}
                </span>
              )}
            </div>

            {(lookup?.reading || lookup?.romaji_or_ipa) && (
              <p
                className="mt-1 font-mono text-xs text-muted-foreground"
                data-ocid="reading.phonetic"
              >
                {lookup.reading && lookup.reading !== selection.surface && (
                  <span lang={language} className="font-body">
                    {lookup.reading}
                  </span>
                )}
                {lookup.reading &&
                  lookup.reading !== selection.surface &&
                  lookup.romaji_or_ipa && (
                    <span className="mx-1.5 text-border">/</span>
                  )}
                {lookup.romaji_or_ipa}
              </p>
            )}
          </div>

          <ToolButton
            label="朗读单词"
            onClick={() => void speak(selection.surface, language, rate)}
            ocid="reading.speak.button"
          >
            <Volume2 className="size-4" />
          </ToolButton>
          <ToolButton
            label={
              marked
                ? `取消收藏「${existingBm?.surface}」`
                : hasLemma
                  ? `收藏原型「${lemma}」`
                  : "标为生词"
            }
            pressed={marked}
            onClick={handleWordBookmark}
            ocid="reading.mark.toggle"
            className={cn(
              marked && "text-accent hover:bg-muted hover:text-accent",
            )}
          >
            {marked ? (
              <BookmarkCheck className="size-4" />
            ) : (
              <Bookmark className="size-4" />
            )}
          </ToolButton>
        </div>

        {loading && (
          <div className="mt-5 flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="size-3.5 animate-spin text-primary" />
            <span>查询中…</span>
          </div>
        )}

        {!loading && lookup && !isOffline && (
          <>
            {lookup.context_meaning_zh ? (
              <p
                className="mt-4 text-sm leading-relaxed text-foreground"
                data-ocid="reading.meaning"
              >
                {lookup.context_meaning_zh}
              </p>
            ) : (
              contextLoading && (
                <div className="mt-4 flex items-center gap-1.5 text-xs text-muted-foreground">
                  <Loader2 className="size-3 animate-spin text-primary" />
                  <span>正在结合台词补充语境释义…</span>
                </div>
              )
            )}

            {(lookup.context_note || lookup.dict_meanings.length > 0) && (
              <dl className="mt-4 seam-t seam-b text-xs [&>div+div]:seam-t">
                {lookup.context_note && (
                  <div className="flex gap-4 py-2.5">
                    <dt className="w-14 shrink-0 text-muted-foreground">语境</dt>
                    <dd className="min-w-0 flex-1 leading-relaxed text-foreground/90">
                      {lookup.context_note}
                    </dd>
                  </div>
                )}
                {lookup.dict_meanings.length > 0 && (
                  <div className="flex gap-4 py-2.5">
                    <dt className="w-14 shrink-0 text-muted-foreground">词典</dt>
                    <dd className="min-w-0 flex-1 space-y-1 leading-relaxed text-foreground/90">
                      {lookup.dict_meanings.map((m, idx) => (
                        <div key={`${idx}-${m}`}>
                          {lookup.dict_meanings.length > 1
                            ? `${idx + 1}. ${m}`
                            : m}
                        </div>
                      ))}
                    </dd>
                  </div>
                )}
              </dl>
            )}

            <SavedCardNoteBlock
              bookmark={existingBm}
              language={language}
              onSaveNote={handleSaveCardNote}
            />

            <div className="mt-3">
              <button
                type="button"
                data-ocid="reading.ask_ai.button"
                onClick={() => prefillAskInput(selection.surface)}
                className="inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
              >
                <MessageCircle className="size-3.5 text-primary" />
                <span>向 AI 追问此词</span>
              </button>
            </div>
          </>
        )}

        {!loading && (!lookup || isOffline) && (
          <>
            <SavedCardNoteBlock
              bookmark={existingBm}
              language={language}
              onSaveNote={handleSaveCardNote}
            />
            <div className="mt-4 pt-2">
              <button
                type="button"
                data-ocid="reading.ask_ai_fallback.button"
                onClick={() => prefillAskInput(selection.surface)}
                className="inline-flex h-8 items-center gap-1.5 rounded-md bg-secondary px-3 text-xs text-foreground transition-smooth hover:bg-muted"
              >
                <MessageCircle className="size-3.5 text-primary" />
                <span>向 AI 追问此词</span>
              </button>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
