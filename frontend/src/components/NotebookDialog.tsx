import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { echoApi } from "@/lib/api";
import { speak } from "@/lib/speech";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import type {
  BookmarkItem,
  DailyExposurePoint,
  KnowledgeNoteItem,
  StudySummaryResponse,
} from "@/types/echo";
import {
  Check,
  Copy,
  Loader2,
  Pencil,
  Search,
  Send,
  Trash2,
  Volume2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { FlashcardDeck, isBookmarkDue } from "./FlashcardDeck";
import { MarkdownText } from "./MarkdownText";

type Tab = "flashcards" | "bookmarks" | "notes" | "overview";
type KindFilter = "all" | "vocab" | "sentence";

function isSentenceBookmark(item: BookmarkItem): boolean {
  return Boolean(item.cue_text && item.surface.trim() === item.cue_text.trim());
}

function ExposureTrendChart({ points }: { points: DailyExposurePoint[] }) {
  const maxVal = Math.max(
    10,
    ...points.map((p) => Math.max(p.words_exposed, p.saved_count)),
  );

  return (
    <div className="rounded-lg border bg-background/50 p-4">
      <div className="mb-3 flex items-center justify-between text-xs">
        <span className="font-medium text-foreground">近 7 日精听与积累趋势</span>
        <div className="flex items-center gap-3 text-[11px] text-muted-foreground">
          <span className="inline-flex items-center gap-1.5">
            <span className="size-2 rounded-xs bg-primary/80" />
            接触词汇
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="size-2 rounded-xs bg-foreground/50" />
            新增收藏/笔记
          </span>
        </div>
      </div>

      <div className="grid h-36 grid-cols-7 items-end gap-2 pt-3">
        {points.map((pt) => {
          const expPct = Math.max(
            pt.words_exposed > 0 ? 8 : 2,
            Math.round((pt.words_exposed / maxVal) * 100),
          );
          const savedPct = Math.max(
            pt.saved_count > 0 ? 8 : 0,
            Math.round((pt.saved_count / maxVal) * 100),
          );
          return (
            <div
              key={pt.date}
              className="flex h-full flex-col items-center justify-end gap-1.5"
            >
              <div className="flex h-28 w-full items-end justify-center gap-1.5">
                <div className="flex h-full flex-col items-center justify-end gap-1">
                  {pt.words_exposed > 0 && (
                    <span className="font-mono text-[10px] leading-none tabular text-foreground/85">
                      {pt.words_exposed}
                    </span>
                  )}
                  <div
                    title={`${pt.date} 真实接触词汇：${pt.words_exposed}（精听 ${pt.lines_listened} 句）`}
                    style={{ height: `${expPct}%` }}
                    className={cn(
                      "w-3.5 rounded-t-xs transition-all",
                      pt.words_exposed > 0 ? "bg-primary/80" : "bg-border/50",
                    )}
                  />
                </div>
                {pt.saved_count > 0 && (
                  <div className="flex h-full flex-col items-center justify-end gap-1">
                    <span className="font-mono text-[9px] leading-none tabular text-muted-foreground">
                      {pt.saved_count}
                    </span>
                    <div
                      title={`${pt.date} 新增收藏与笔记：${pt.saved_count}`}
                      style={{ height: `${savedPct}%` }}
                      className="w-2.5 rounded-t-xs bg-foreground/50 transition-all"
                    />
                  </div>
                )}
              </div>
              <span className="font-mono text-[10px] tabular text-muted-foreground">
                {pt.label}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function NotebookBody() {
  const bookmarksMap = useSession((s) => s.bookmarks);
  const rate = useSession((s) => s.rate);
  const removeBookmarkByKey = useSession((s) => s.removeBookmarkByKey);
  const upsertBookmark = useSession((s) => s.upsertBookmark);
  const syncBookmarksFromServer = useSession((s) => s.syncBookmarksFromServer);
  const setOpen = useSession((s) => s.setOpen);

  const dueFlashcardCount = useMemo(
    () =>
      Object.values(bookmarksMap).filter((item) => isBookmarkDue(item)).length,
    [bookmarksMap],
  );

  const [tab, setTab] = useState<Tab>(() =>
    dueFlashcardCount > 0 ? "flashcards" : "bookmarks",
  );
  const [kindFilter, setKindFilter] = useState<KindFilter>("all");
  const [query, setQuery] = useState("");
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [noteDraft, setNoteDraft] = useState("");
  const [savingNote, setSavingNote] = useState(false);

  const [notes, setNotes] = useState<KnowledgeNoteItem[]>([]);
  const [notesLoading, setNotesLoading] = useState(false);
  const [noteQuery, setNoteQuery] = useState("");

  const [summary, setSummary] = useState<StudySummaryResponse | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(false);
  const [syncingImcp, setSyncingImcp] = useState(false);
  const [copiedDigest, setCopiedDigest] = useState(false);

  useEffect(() => {
    void syncBookmarksFromServer();
  }, [syncBookmarksFromServer]);

  useEffect(() => {
    if (tab !== "notes") return;
    let cancelled = false;
    setNotesLoading(true);
    echoApi
      .listKnowledgeNotes()
      .then((res) => {
        if (!cancelled) setNotes(res);
      })
      .catch(() => {
        if (!cancelled) setNotes([]);
      })
      .finally(() => {
        if (!cancelled) setNotesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [tab]);

  useEffect(() => {
    if (tab !== "overview") return;
    let cancelled = false;
    setSummaryLoading(true);
    echoApi
      .getStudySummary()
      .then((res) => {
        if (!cancelled) setSummary(res);
      })
      .catch(() => {
        if (!cancelled) setSummary(null);
      })
      .finally(() => {
        if (!cancelled) setSummaryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [tab]);

  const sortedBookmarks = useMemo(() => {
    const q = query.trim().toLowerCase();
    return Object.values(bookmarksMap)
      .filter((item) => {
        const isSent = isSentenceBookmark(item);
        if (kindFilter === "vocab" && isSent) return false;
        if (kindFilter === "sentence" && !isSent) return false;
        if (!q) return true;
        return (
          item.surface.toLowerCase().includes(q) ||
          item.reading.toLowerCase().includes(q) ||
          item.meaning.toLowerCase().includes(q) ||
          item.cue_text.toLowerCase().includes(q) ||
          (item.context_surface ?? "").toLowerCase().includes(q) ||
          (item.usage_note ?? "").toLowerCase().includes(q)
        );
      })
      .sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""));
  }, [bookmarksMap, kindFilter, query]);

  const filteredNotes = useMemo(() => {
    const q = noteQuery.trim().toLowerCase();
    if (!q) return notes;
    return notes.filter(
      (n) =>
        n.title.toLowerCase().includes(q) ||
        n.summary.toLowerCase().includes(q) ||
        n.examples.some(
          (ex) =>
            ex.text.toLowerCase().includes(q) ||
            ex.translation.toLowerCase().includes(q),
        ),
    );
  }, [notes, noteQuery]);

  const startEditBookmarkNote = (item: BookmarkItem) => {
    if (editingKey === item.key) {
      setEditingKey(null);
      setNoteDraft("");
      return;
    }
    setEditingKey(item.key);
    setNoteDraft(item.usage_note ?? "");
  };

  const cancelEditBookmarkNote = () => {
    setEditingKey(null);
    setNoteDraft("");
  };

  const handleSaveBookmarkNote = async (item: BookmarkItem) => {
    if (savingNote) return;
    setSavingNote(true);
    try {
      const nextNote = noteDraft.trim();
      const saved = await upsertBookmark({
        language: item.language,
        surface: item.surface,
        usage_note: nextNote,
        replace_usage_note: true,
      });
      if (saved) {
        toast.success(nextNote ? "已保存笔记" : "已清空笔记");
        setEditingKey(null);
        setNoteDraft("");
      }
    } finally {
      setSavingNote(false);
    }
  };

  const handleDeleteNote = async (noteId: string) => {
    setNotes((prev) => prev.filter((n) => n.note_id !== noteId));
    try {
      await echoApi.deleteKnowledgeNote(noteId);
    } catch {
      // ignore offline error
    }
  };

  const copyText = async (text: string, msg = "已复制") => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success(msg);
    } catch {
      toast.error("复制失败");
    }
  };

  const handleSyncImcp = async () => {
    if (!summary?.imcp_configured) {
      setOpen("notebookOpen", false);
      setOpen("settingsOpen", true);
      toast.info("请先在设置中填写 MCP 同步地址");
      return;
    }
    setSyncingImcp(true);
    try {
      await echoApi.syncImcp(summary.date);
      toast.success("已同步至 MCP");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "同步失败");
    } finally {
      setSyncingImcp(false);
    }
  };

  return (
    <>
      <header className="flex h-14 shrink-0 items-center justify-between seam-b px-6">
        <div className="flex items-center gap-4">
          <DialogTitle className="font-display text-lg font-medium tracking-wide text-foreground">
            学习本
          </DialogTitle>
          <DialogDescription className="sr-only">
            查看收藏的词条与句子、沉淀的语法知识笔记以及词汇浏览趋势图表
          </DialogDescription>

          <div
            role="tablist"
            className="inline-flex rounded-md bg-secondary/70 p-0.5 text-xs"
          >
            <button
              type="button"
              role="tab"
              aria-selected={tab === "flashcards"}
              onClick={() => setTab("flashcards")}
              data-ocid="notebook.flashcards.tab"
              className={cn(
                "rounded px-2.5 py-1 transition-smooth",
                tab === "flashcards"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              闪卡{dueFlashcardCount > 0 ? `（${dueFlashcardCount}）` : ""}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "bookmarks"}
              onClick={() => setTab("bookmarks")}
              data-ocid="notebook.bookmarks.tab"
              className={cn(
                "rounded px-2.5 py-1 transition-smooth",
                tab === "bookmarks"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              收藏词句（{Object.keys(bookmarksMap).length}）
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "notes"}
              onClick={() => setTab("notes")}
              data-ocid="notebook.notes.tab"
              className={cn(
                "rounded px-2.5 py-1 transition-smooth",
                tab === "notes"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              知识笔记
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "overview"}
              onClick={() => setTab("overview")}
              data-ocid="notebook.today.tab"
              className={cn(
                "rounded px-2.5 py-1 transition-smooth",
                tab === "overview"
                  ? "bg-background text-foreground shadow-xs"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              学习概览
            </button>
          </div>
        </div>

        <DialogClose
          className="grid size-8 place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          aria-label="关闭"
          data-ocid="notebook.close_button"
        >
          <X className="size-4" />
        </DialogClose>
      </header>

      {tab === "flashcards" ? (
        <FlashcardDeck />
      ) : tab === "bookmarks" ? (
        <div className="flex min-h-0 flex-1 flex-col px-6 py-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <div className="inline-flex rounded-md bg-secondary/60 p-0.5 text-xs">
              {(
                [
                  ["all", "全部"],
                  ["vocab", "词条"],
                  ["sentence", "句子"],
                ] as const
              ).map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => setKindFilter(val)}
                  className={cn(
                    "rounded px-2.5 py-1 transition-smooth",
                    kindFilter === val
                      ? "bg-background text-foreground shadow-xs"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="relative w-56">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="搜索词条、释义或原句"
                className="h-8 w-full rounded-md border bg-background pl-8 pr-2.5 text-xs text-foreground placeholder:text-muted-foreground/60 focus:border-ring/70 focus:outline-none"
              />
            </div>
          </div>

          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto scrollbar-thin pr-1">
            {sortedBookmarks.length === 0 ? (
              <div className="flex h-48 items-center justify-center text-xs text-muted-foreground">
                {Object.keys(bookmarksMap).length === 0
                  ? "可在精读面板收藏词条，或在视频下方字幕栏点击「收藏」保存整句"
                  : "没有匹配的收藏项"}
              </div>
            ) : (
              sortedBookmarks.map((item) => {
                const isSent = isSentenceBookmark(item);
                const isEditingNote = editingKey === item.key;
                return (
                  <div
                    key={item.key}
                    className={cn(
                      "group rounded-lg border bg-background/50 px-4 py-3 transition-smooth hover:bg-secondary/40",
                      isEditingNote && "border-ring/50 bg-secondary/30",
                    )}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-baseline gap-2">
                          <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px] text-muted-foreground">
                            {isSent ? "句" : "词"}
                          </span>
                          <span
                            lang={item.language}
                            className="text-sm font-medium text-foreground"
                          >
                            {item.surface}
                          </span>
                          {item.reading && item.reading !== item.surface && (
                            <span className="font-mono text-xs text-muted-foreground">
                              {item.reading}
                            </span>
                          )}
                          {!isSent &&
                            item.context_surface &&
                            item.context_surface !== item.surface && (
                              <span
                                lang={item.language}
                                className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary"
                              >
                                剧中：{item.context_surface}
                              </span>
                            )}
                        </div>
                        {item.meaning && (
                          <p className="mt-1 text-xs text-foreground/85">
                            {item.meaning}
                          </p>
                        )}
                        {isEditingNote ? (
                          <form
                            onSubmit={(e) => {
                              e.preventDefault();
                              void handleSaveBookmarkNote(item);
                            }}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") {
                                e.preventDefault();
                                cancelEditBookmarkNote();
                              }
                            }}
                            className="mt-2 space-y-2"
                          >
                            <textarea
                              autoFocus
                              lang={item.language}
                              rows={3}
                              value={noteDraft}
                              onChange={(e) => setNoteDraft(e.target.value)}
                              placeholder={
                                isSent
                                  ? "写下这句的语气、用法或记忆点…"
                                  : "补充常见变形、搭配或记忆点…"
                              }
                              className="w-full resize-y rounded border bg-background px-2.5 py-1.5 text-xs leading-relaxed text-foreground focus:border-ring/70 focus:outline-none"
                              data-ocid="notebook.bookmark.note_input"
                            />
                            <div className="flex items-center justify-end gap-1.5">
                              <button
                                type="button"
                                onClick={cancelEditBookmarkNote}
                                className="inline-flex h-6 items-center rounded px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                              >
                                取消
                              </button>
                              <button
                                type="submit"
                                disabled={savingNote}
                                data-ocid="notebook.bookmark.note_save.button"
                                className="inline-flex h-6 items-center gap-1 rounded bg-primary px-2.5 text-[11px] font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-50"
                              >
                                {savingNote ? (
                                  <Loader2 className="size-3 animate-spin" />
                                ) : (
                                  <Check className="size-3" />
                                )}
                                <span>保存笔记</span>
                              </button>
                            </div>
                          </form>
                        ) : item.usage_note ? (
                          <p
                            lang={item.language}
                            className="mt-1.5 whitespace-pre-wrap rounded bg-secondary/35 px-2.5 py-1.5 text-[11px] leading-relaxed text-muted-foreground/90"
                            data-ocid="notebook.bookmark.note_text"
                          >
                            {item.usage_note}
                          </p>
                        ) : null}
                        {!isSent && item.cue_text && (
                          <p
                            lang={item.language}
                            className="mt-1.5 truncate text-xs text-muted-foreground"
                          >
                            {item.cue_text}
                          </p>
                        )}
                      </div>

                      <div className="flex shrink-0 items-center gap-1 opacity-75 transition-smooth group-hover:opacity-100">
                        <button
                          type="button"
                          aria-label={item.usage_note ? "编辑笔记" : "添加笔记"}
                          title={item.usage_note ? "编辑笔记" : "添加笔记"}
                          onClick={() => startEditBookmarkNote(item)}
                          data-ocid="notebook.bookmark.note_button"
                          className={cn(
                            "grid size-7 place-items-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground",
                            isEditingNote && "bg-secondary text-foreground",
                            !item.usage_note && "text-primary/80",
                          )}
                        >
                          <Pencil className="size-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="朗读"
                          onClick={() =>
                            void speak(item.surface, item.language, rate)
                          }
                          className="grid size-7 place-items-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground"
                        >
                          <Volume2 className="size-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="复制"
                          onClick={() =>
                            void copyText(
                              `${item.surface}${item.meaning ? ` — ${item.meaning}` : ""}`,
                            )
                          }
                          className="grid size-7 place-items-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground"
                        >
                          <Copy className="size-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="移除"
                          onClick={() => void removeBookmarkByKey(item.key)}
                          className="grid size-7 place-items-center rounded text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                        >
                          <Trash2 className="size-3.5" />
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      ) : tab === "notes" ? (
        <div className="flex min-h-0 flex-1 flex-col px-6 py-4">
          <div className="mb-3 flex items-center justify-end">
            <div className="relative w-64">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <input
                type="text"
                value={noteQuery}
                onChange={(e) => setNoteQuery(e.target.value)}
                placeholder="搜索语法标题、解析或例句"
                className="h-8 w-full rounded-md border bg-background pl-8 pr-2.5 text-xs text-foreground placeholder:text-muted-foreground/60 focus:border-ring/70 focus:outline-none"
              />
            </div>
          </div>

          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto scrollbar-thin pr-1">
            {notesLoading ? (
              <div className="flex h-48 items-center justify-center">
                <Loader2 className="size-5 animate-spin text-muted-foreground" />
              </div>
            ) : filteredNotes.length === 0 ? (
              <div className="flex h-48 items-center justify-center text-center text-xs text-muted-foreground">
                {notes.length === 0
                  ? "与右侧 AI 讨论语法、结构或例句后，点击「记入笔记」即可沉淀到这里；相同语法点的新句子会自动归并"
                  : "没有匹配的知识笔记"}
              </div>
            ) : (
              filteredNotes.map((note) => (
                <div
                  key={note.note_id}
                  className="group rounded-lg border bg-background/50 p-4"
                >
                  <div className="flex items-start justify-between gap-2">
                    <h4
                      lang={note.language}
                      className="text-sm font-medium text-foreground"
                    >
                      {note.title}
                    </h4>
                    <button
                      type="button"
                      aria-label="删除笔记"
                      onClick={() => void handleDeleteNote(note.note_id)}
                      className="grid size-6 place-items-center rounded text-muted-foreground opacity-60 hover:bg-destructive/10 hover:text-destructive group-hover:opacity-100"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
                  </div>

                  {note.summary && (
                    <MarkdownText text={note.summary} className="mt-2" />
                  )}

                  {note.examples.length > 0 && (
                    <div className="mt-3 space-y-1.5 border-t pt-2.5">
                      {note.examples.map((ex, i) => (
                        <div key={`${note.note_id}-${i}`} className="text-xs">
                          <span lang={note.language} className="text-foreground">
                            {ex.text}
                          </span>
                          {ex.translation && (
                            <span className="ml-2 text-muted-foreground">
                              {ex.translation}
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      ) : summaryLoading ? (
        <div className="flex flex-1 items-center justify-center">
          <Loader2 className="size-5 animate-spin text-muted-foreground" />
        </div>
      ) : !summary ? (
        <div className="flex flex-1 items-center justify-center text-xs text-muted-foreground">
          暂无统计记录
        </div>
      ) : (
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto scrollbar-thin px-6 py-5">
          {/* Real playback & saved knowledge metrics */}
          <div className="grid grid-cols-3 gap-3">
            <div className="rounded-lg border bg-background/50 px-4 py-3">
              <div className="text-[11px] text-muted-foreground">
                精听台词（句）
              </div>
              <div className="mt-1 font-mono text-xl text-foreground">
                {summary.lines_listened}
              </div>
            </div>
            <div className="rounded-lg border bg-background/50 px-4 py-3">
              <div className="text-[11px] text-muted-foreground">
                接触词汇（词根）
              </div>
              <div className="mt-1 font-mono text-xl text-foreground">
                {summary.words_exposed}
              </div>
            </div>
            <div className="rounded-lg border bg-background/50 px-4 py-3">
              <div className="text-[11px] text-muted-foreground">
                今日新增收藏/笔记
              </div>
              <div className="mt-1 font-mono text-xl text-foreground">
                {summary.saved_today}
              </div>
            </div>
          </div>

          <ExposureTrendChart points={summary.daily_trend ?? []} />

          {/* Knowledge-focused Markdown digest */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-foreground">
                今日知识点与待复习清单
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    void navigator.clipboard
                      .writeText(summary.markdown_digest)
                      .then(() => {
                        setCopiedDigest(true);
                        window.setTimeout(() => setCopiedDigest(false), 1500);
                      });
                  }}
                  className="inline-flex h-7 items-center gap-1 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted"
                >
                  {copiedDigest ? (
                    <Check className="size-3 text-primary" />
                  ) : (
                    <Copy className="size-3" />
                  )}
                  <span>{copiedDigest ? "已复制" : "复制笔记"}</span>
                </button>

                <button
                  type="button"
                  disabled={syncingImcp}
                  onClick={() => void handleSyncImcp()}
                  data-ocid="notebook.sync_imcp.button"
                  className="inline-flex h-7 items-center gap-1 rounded-md bg-primary px-2.5 text-xs font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-50"
                >
                  {syncingImcp ? (
                    <Loader2 className="size-3 animate-spin" />
                  ) : (
                    <Send className="size-3" />
                  )}
                  <span>同步至 MCP</span>
                </button>
              </div>
            </div>

            <div className="rounded-lg border bg-background/60 p-4">
              <MarkdownText text={summary.markdown_digest} />
            </div>
          </div>
        </div>
      )}
    </>
  );
}

export function NotebookDialog() {
  const open = useSession((s) => s.notebookOpen);
  const setOpen = useSession((s) => s.setOpen);

  return (
    <Dialog open={open} onOpenChange={(v) => setOpen("notebookOpen", v)}>
      <DialogContent
        showCloseButton={false}
        className="source-dialog flex h-[min(640px,85vh)] max-w-2xl flex-col gap-0 overflow-hidden border-0 p-0 sm:max-w-2xl"
        data-ocid="notebook.dialog"
      >
        {open && <NotebookBody />}
      </DialogContent>
    </Dialog>
  );
}
