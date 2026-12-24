import { echoApi } from "@/lib/api";
import { cueIndexAt, formatTime } from "@/lib/time";
import { cn } from "@/lib/utils";
import {
  cueDiscussionId,
  getThreadForCue,
  sessionKeyOf,
  useSession,
} from "@/store/useSession";
import type { WebSearchEvent, WebSearchMode } from "@/types/echo";
import {
  ArrowUp,
  BookmarkPlus,
  Check,
  Globe,
  Loader2,
  MessageCircle,
  PanelRightClose,
  Trash2,
  Undo2,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { MarkdownText } from "./MarkdownText";
import { Segmented } from "./source/parts";

function CtxRow({
  label,
  children,
  dim,
}: {
  label: string;
  children: string;
  dim?: boolean;
}) {
  return (
    <div className="flex items-baseline gap-2">
      <span className="w-9 shrink-0 font-mono text-[10px] text-muted-foreground">
        {label}
      </span>
      <span
        className={cn(
          "min-w-0 flex-1 truncate text-xs",
          dim ? "text-muted-foreground" : "text-foreground",
        )}
      >
        {children}
      </span>
    </div>
  );
}

function SearchTrace({ search }: { search: WebSearchEvent }) {
  if (search.status === "running") {
    return (
      <p
        className="mt-1 inline-flex items-center gap-1 text-[10px] text-muted-foreground"
        data-ocid="ai.search.running"
      >
        <Loader2 className="size-3 animate-spin" />
        正在联网检索…
      </p>
    );
  }
  if (search.status === "failed") {
    return (
      <p
        className="mt-1 text-[10px] text-muted-foreground"
        data-ocid="ai.search.failed"
      >
        联网检索不可用（{search.message || search.error || "未知原因"}），已按离线作答
      </p>
    );
  }
  const sources = search.sources ?? [];
  return (
    <div
      className="mt-1.5 rounded-md border bg-background/60 px-2 py-1.5 text-[10px] text-muted-foreground"
      data-ocid="ai.search.sources"
    >
      <div className="flex items-center gap-1">
        <Globe className="size-3 text-primary" />
        <span>
          已联网检索 · {sources.length} 个来源
          {search.model ? ` · ${search.model}` : ""}
        </span>
      </div>
      {sources.length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {sources.map((src, idx) => (
            <li key={src.url} className="min-w-0">
              <a
                href={src.url}
                target="_blank"
                rel="noreferrer"
                className="block truncate transition-smooth hover:text-foreground"
                title={src.title || src.url}
              >
                [{idx + 1}] {src.title || src.url}
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function AIDrawer({
  overlayMode = false,
  embedded = false,
}: {
  overlayMode?: boolean;
  embedded?: boolean;
}) {
  const open = useSession((s) => s.aiOpen);
  const setOpen = useSession((s) => s.setOpen);
  const sessionId = useSession((s) => s.sessionId);
  const title = useSession((s) => s.title);
  const data = useSession((s) => s.data);
  const t = useSession((s) => s.currentTime);
  const selection = useSession((s) => s.selection);
  const threads = useSession((s) => s.threads);
  const aiStreamingThreadKey = useSession((s) => s.aiStreamingThreadKey);
  const aiDraft = useSession((s) => s.aiDraft);
  const aiFocusNonce = useSession((s) => s.aiFocusNonce);
  const aiWebSearchMode = useSession((s) => s.aiWebSearchMode);
  const recomputingCueIdx = useSession((s) => s.recomputingCueIdx);
  const pendingPatch = useSession((s) => s.pendingPatch);
  const proposingPatch = useSession((s) => s.proposingPatch);
  const lastCueUndo = useSession((s) => s.lastCueUndo);
  const setAiDraft = useSession((s) => s.setAiDraft);
  const setAiWebSearchMode = useSession((s) => s.setAiWebSearchMode);
  const clearSelection = useSession((s) => s.clearSelection);
  const askAI = useSession((s) => s.askAI);
  const clearCueDiscussion = useSession((s) => s.clearCueDiscussion);
  const proposePatchForCue = useSession((s) => s.proposePatchForCue);
  const togglePatchOp = useSession((s) => s.togglePatchOp);
  const dismissPendingPatch = useSession((s) => s.dismissPendingPatch);
  const applySelectedPatchOps = useSession((s) => s.applySelectedPatchOps);
  const undoLastCueEdit = useSession((s) => s.undoLastCueEdit);

  const scrollerRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [savingNote, setSavingNote] = useState(false);
  const [noteTrimOpen, setNoteTrimOpen] = useState(false);
  const [noteTitleDraft, setNoteTitleDraft] = useState("");
  const [noteBodyDraft, setNoteBodyDraft] = useState("");

  const cues = data.cues;
  const activePos = Math.max(0, cueIndexAt(cues, t));
  const cue = cues[activePos];
  const prevCue = cues[activePos - 1];
  const nextCue = cues[activePos + 1];

  const sKey = sessionKeyOf({ sessionId, title });
  const threadKey = cue ? cueDiscussionId(sKey, cue) : `${sKey}:none`;
  const thread = getThreadForCue(threads, sKey, cue);
  const isStreaming =
    aiStreamingThreadKey === threadKey ||
    (cue ? aiStreamingThreadKey === `${sKey}:${cue.index}` : false);

  const activePatch =
    cue &&
    pendingPatch &&
    pendingPatch.sessionKey === sKey &&
    pendingPatch.cueIndex === cue.index
      ? pendingPatch
      : null;

  const selectedOps = activePatch
    ? activePatch.ops.filter((op) => activePatch.selectedIds.includes(op.op_id))
    : [];

  const canUndoCue =
    cue &&
    lastCueUndo &&
    lastCueUndo.cueIndex === cue.index &&
    lastCueUndo.sessionId === (sessionId ?? sKey);

  const selectedSurface =
    cue && selection?.cueIndex === cue.index
      ? selection.kind === "phrase"
        ? selection.phrase.surface
        : selection.surface
      : null;

  const prefillSuggestion = selectedSurface
    ? `追问「${selectedSurface}」：`
    : "追问这一句：";

  const lastMessageTextLen = thread[thread.length - 1]?.text.length ?? 0;

  useEffect(() => {
    const el = scrollerRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight });
  }, [thread.length, lastMessageTextLen, threadKey]);

  // Focus & move cursor to end whenever user clicks "向 AI 追问此词/短语"
  useEffect(() => {
    if ((!embedded && !open) || aiFocusNonce === 0) return;
    const timer = window.setTimeout(() => {
      const el = inputRef.current;
      if (!el) return;
      el.focus();
      const len = el.value.length;
      el.setSelectionRange(len, len);
    }, 20);
    return () => window.clearTimeout(timer);
  }, [aiFocusNonce, open, embedded]);

  useEffect(() => {
    setNoteTrimOpen(false);
  }, [threadKey]);

  if (!embedded && !open) return null;

  const send = (q: string) => {
    const text = q.trim();
    if (!text || isStreaming || !cue) return;
    void askAI(text);
  };

  return (
    <aside
      className={cn(
        embedded
          ? "relative flex h-full w-full min-w-0 flex-col bg-card"
          : "panel-surface seam-l flex w-[320px] shrink-0 flex-col animate-slide-in-right dark:bg-popover",
        !embedded && (overlayMode ? "h-full shadow-elevated" : "dark:shadow-elevated"),
      )}
      aria-label="提问面板"
      data-ocid="ai.panel"
    >
      {/* Subtle bubble icon mark in embedded mode (no solid header bar) */}
      {embedded && (
        <div
          aria-hidden
          className="pointer-events-none absolute left-4 top-3 z-10 flex items-center text-muted-foreground/55"
        >
          <MessageCircle className="size-3.5" />
        </div>
      )}
      {/* Header & Video Context: rendered ONLY in standalone video drawer, completely omitted in embedded Article Mode */}
      {!embedded && (
        <>
          <header className="flex h-10 shrink-0 items-center justify-between seam-b px-3">
            {cue && thread.length > 0 ? (
              <button
                type="button"
                disabled={isStreaming}
                data-ocid="ai.clear_thread.button"
                onClick={() => clearCueDiscussion(cue.index)}
                title="清空本句的历史对话记录"
                className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-destructive disabled:opacity-40"
              >
                <Trash2 className="size-3.5" />
                <span>清空对话</span>
              </button>
            ) : (
              <span />
            )}
            <button
              type="button"
              aria-label="收起面板"
              data-ocid="ai.collapse.button"
              onClick={() => setOpen("aiOpen", false)}
              className="flex size-7 items-center justify-center rounded-md text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              <PanelRightClose className="size-4" />
            </button>
          </header>

          <div
            className="space-y-1.5 seam-b px-4 py-3"
            data-ocid="ai.context.section"
          >
            <div className="mb-2 flex items-center gap-1.5">
              <span className="rounded-sm border px-1.5 py-0.5 font-mono text-[10px] tabular text-foreground">
                {formatTime(t)}
              </span>
              {selectedSurface && (
                <button
                  type="button"
                  lang={data.language}
                  onClick={clearSelection}
                  title="点击取消词条限定，改为追问整句"
                  className="inline-flex min-w-0 items-center gap-1 rounded-sm border px-1.5 py-0.5 font-mono text-[10px] text-foreground transition-smooth hover:bg-secondary"
                  data-ocid="ai.context.selection"
                >
                  <span className="truncate">「{selectedSurface}」</span>
                  <X className="size-2.5 shrink-0 text-muted-foreground" />
                </button>
              )}
            </div>
            <CtxRow label="上一句" dim>
              {prevCue ? prevCue.text : "—"}
            </CtxRow>
            <CtxRow label="当前">{cue ? cue.text : "—"}</CtxRow>
            <CtxRow label="下一句" dim>
              {nextCue ? nextCue.text : "—"}
            </CtxRow>
          </div>
        </>
      )}

      {/* Conversation stream */}
      <div
        ref={scrollerRef}
        data-selection-zone="ai-chat"
        className={cn(
          "min-h-0 flex-1 space-y-4 overflow-y-auto scrollbar-thin px-4",
          embedded
            ? "pb-3 pt-8 [mask-image:linear-gradient(to_bottom,transparent_0px,transparent_8px,black_34px,black_100%)] [-webkit-mask-image:linear-gradient(to_bottom,transparent_0px,transparent_8px,black_34px,black_100%)]"
            : "py-4",
        )}
        data-ocid="ai.thread.list"
      >
        {thread.map((m, i) =>
          m.role === "user" ? (
            <div
              key={m.id}
              className="flex justify-end animate-fade-in"
              data-ocid={`ai.thread.item.${i + 1}`}
            >
              <p className="ml-auto max-w-[85%] whitespace-pre-wrap break-words bubble-user px-3.5 py-2 text-sm leading-relaxed">
                {m.text}
              </p>
            </div>
          ) : (
            <div
              key={m.id}
              className="w-full min-w-0 animate-fade-in"
              data-ocid={`ai.thread.item.${i + 1}`}
            >
              <MarkdownText
                text={m.text}
                streaming={m.streaming}
                className="bubble-ai w-full min-w-0"
              />
              {m.search && <SearchTrace search={m.search} />}
            </div>
          ),
        )}
      </div>

      {/* Clean input box with surgical patch preview card, undo, & 1-click apply */}
      <div className="seam-t p-3">
        {activePatch && cue && (
          <div
            className="mb-2.5 rounded-md border bg-background/95 p-2.5 text-xs shadow-sm animate-fade-in"
            data-ocid="ai.patch_preview.card"
          >
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="font-medium text-foreground">待应用修改预览</span>
              {activePatch.provider && (
                <span className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                  {activePatch.provider}
                </span>
              )}
            </div>
            <div className="max-h-40 space-y-1.5 overflow-y-auto scrollbar-thin pr-0.5">
              {activePatch.ops.map((op) => {
                const checked = activePatch.selectedIds.includes(op.op_id);
                return (
                  <label
                    key={op.op_id}
                    className="flex cursor-pointer items-start gap-2 rounded px-1.5 py-1 transition-smooth hover:bg-secondary/60"
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => togglePatchOp(op.op_id)}
                      className="mt-0.5 size-3.5 shrink-0 accent-primary"
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block text-[11px] font-medium text-foreground">
                        {op.label}
                      </span>
                      {(op.before || op.after) && (
                        <span className="mt-0.5 block break-words font-mono text-[10px] text-muted-foreground">
                          <span className="line-through opacity-70">
                            {op.before || "（空）"}
                          </span>
                          <span className="mx-1 text-foreground/60">→</span>
                          <span className="text-primary">
                            {op.after || "（空）"}
                          </span>
                        </span>
                      )}
                    </span>
                  </label>
                );
              })}
            </div>
            <div className="mt-2.5 flex items-center justify-end gap-1.5 border-t pt-2">
              <button
                type="button"
                onClick={dismissPendingPatch}
                data-ocid="ai.patch_cancel.button"
                className="h-6 rounded px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
              >
                取消
              </button>
              <button
                type="button"
                disabled={selectedOps.length === 0 || recomputingCueIdx !== null}
                onClick={() => void applySelectedPatchOps(cue.index, selectedOps)}
                data-ocid="ai.patch_confirm.button"
                className="h-6 rounded bg-primary px-2.5 text-[11px] font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-40"
              >
                确认应用 ({selectedOps.length})
              </button>
            </div>
          </div>
        )}

        {cue &&
          noteTrimOpen && (
            <form
              onKeyDown={(e) => {
                e.stopPropagation();
                if (e.key === "Escape") {
                  e.preventDefault();
                  setNoteTrimOpen(false);
                }
              }}
              onSubmit={(e) => {
                e.preventDefault();
                const finalTitle = noteTitleDraft.trim();
                const finalSummary = noteBodyDraft.trim();
                if (!finalTitle || !finalSummary || savingNote) return;
                setSavingNote(true);
                echoApi
                  .saveKnowledgeNote({
                    language: data.language,
                    title: finalTitle,
                    summary: finalSummary,
                    cue_text: cue.text,
                    cue_translation: cue.translation,
                    source_title: title,
                    append: true,
                  })
                  .then(() => {
                    toast.success(`已收入笔记「${finalTitle}」`);
                    setNoteTrimOpen(false);
                  })
                  .catch((err) => {
                    toast.error(
                      err instanceof Error ? err.message : "保存笔记失败",
                    );
                  })
                  .finally(() => setSavingNote(false));
              }}
              className="mb-2.5 space-y-2 rounded-md border bg-background/95 p-2.5 text-xs shadow-sm animate-fade-in"
              data-ocid="ai.save_note_trim.card"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-medium text-foreground">
                  裁剪后记入笔记
                </span>
                <button
                  type="button"
                  onClick={() => setNoteTrimOpen(false)}
                  className="rounded p-0.5 text-muted-foreground hover:bg-secondary hover:text-foreground"
                  aria-label="关闭笔记裁剪"
                >
                  <X className="size-3.5" />
                </button>
              </div>
              <input
                type="text"
                value={noteTitleDraft}
                onChange={(e) => setNoteTitleDraft(e.target.value)}
                placeholder="笔记标题"
                className="h-7 w-full rounded border bg-background px-2 text-xs text-foreground focus:border-ring/70 focus:outline-none"
              />
              <textarea
                rows={4}
                value={noteBodyDraft}
                onChange={(e) => setNoteBodyDraft(e.target.value)}
                placeholder="可删去寒暄，仅保留要记的知识点…"
                className="w-full resize-y rounded border bg-background px-2 py-1.5 text-xs leading-relaxed text-foreground focus:border-ring/70 focus:outline-none scrollbar-thin"
              />
              <div className="flex items-center justify-end gap-1.5">
                <button
                  type="button"
                  onClick={() => setNoteTrimOpen(false)}
                  className="h-6 rounded px-2 text-[11px] text-muted-foreground hover:bg-secondary hover:text-foreground"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={
                    !noteTitleDraft.trim() || !noteBodyDraft.trim() || savingNote
                  }
                  className="inline-flex h-6 items-center gap-1 rounded bg-primary px-2.5 text-[11px] font-medium text-primary-foreground hover:opacity-90 disabled:opacity-40"
                >
                  {savingNote ? (
                    <Loader2 className="size-3 animate-spin" />
                  ) : (
                    <Check className="size-3" />
                  )}
                  <span>保存（追加）</span>
                </button>
              </div>
            </form>
          )}

        {cue &&
          (thread.some(
            (m) => m.role === "ai" && !m.streaming && m.text.trim().length > 0,
          ) ||
            (embedded && thread.length > 0) ||
            canUndoCue) && (
            <div className="mb-2 flex flex-wrap items-center justify-between gap-1.5">
              <div className="flex items-center gap-1">
                {thread.some(
                  (m) => m.role === "ai" && !m.streaming && m.text.trim().length > 0,
                ) && (
                  <button
                    type="button"
                    disabled={isStreaming || savingNote}
                    data-ocid="ai.save_note.button"
                    onClick={() => {
                      const lastAi = [...thread]
                        .reverse()
                        .find(
                          (m) =>
                            m.role === "ai" && !m.streaming && m.text.trim().length > 0,
                        );
                      if (!lastAi) return;
                      const lastUser = [...thread]
                        .reverse()
                        .find((m) => m.role === "user" && m.text.trim().length > 0);
                      const defaultTitle =
                        selectedSurface ||
                        lastUser?.text
                          .replace(/^追问(?:「.*」|这一句)：\s*/, "")
                          .slice(0, 28) ||
                        cue.text.slice(0, 24);

                      // Prefill highlighted chat selection if present inside scrollerRef
                      let selectedInChat = "";
                      const sel = window.getSelection();
                      if (
                        sel &&
                        !sel.isCollapsed &&
                        scrollerRef.current &&
                        sel.anchorNode &&
                        scrollerRef.current.contains(sel.anchorNode)
                      ) {
                        selectedInChat = sel.toString().trim();
                      }

                      setNoteTitleDraft(defaultTitle);
                      setNoteBodyDraft(selectedInChat || lastAi.text.trim());
                      setNoteTrimOpen(true);
                    }}
                    title="预览或裁剪需要沉淀的问答片段再收入「知识笔记」"
                    className="inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground disabled:opacity-40"
                  >
                    {savingNote ? (
                      <Loader2 className="size-3 animate-spin text-primary" />
                    ) : (
                      <BookmarkPlus className="size-3 text-primary" />
                    )}
                    <span>记入笔记</span>
                  </button>
                )}

                {embedded && thread.length > 0 && (
                  <button
                    type="button"
                    disabled={isStreaming}
                    data-ocid="ai.clear_thread.button"
                    onClick={() => clearCueDiscussion(cue.index)}
                    title="清空对话"
                    className="inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-destructive disabled:opacity-40"
                  >
                    <Trash2 className="size-3" />
                    <span>清空</span>
                  </button>
                )}
              </div>

              <div className="flex items-center gap-1">
                {canUndoCue && (
                  <button
                    type="button"
                    disabled={isStreaming || proposingPatch}
                    data-ocid="ai.undo_cue.button"
                    onClick={() => void undoLastCueEdit()}
                    title="撤回本句最近一次修改"
                    className="inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground disabled:opacity-40"
                  >
                    <Undo2 className="size-3 text-primary" />
                    <span>撤回修改</span>
                  </button>
                )}

                {thread.some(
                  (m) =>
                    m.role === "ai" && !m.streaming && m.text.trim().length > 0,
                ) && (
                  <button
                    type="button"
                    disabled={
                      isStreaming || proposingPatch || recomputingCueIdx !== null
                    }
                    data-ocid="ai.apply_to_cue.button"
                    onClick={() => {
                      const customNote =
                        aiDraft.trim() && !aiDraft.endsWith("：")
                          ? aiDraft.trim()
                          : undefined;
                      void proposePatchForCue(cue.index, customNote);
                      if (customNote) setAiDraft("");
                    }}
                    title="根据上方讨论结论生成定向修改预览，勾选后再应用"
                    className="inline-flex h-6 items-center gap-1 rounded px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground disabled:opacity-40"
                  >
                    {proposingPatch ? (
                      <Loader2 className="size-3 animate-spin text-primary" />
                    ) : (
                      <Check className="size-3 text-primary" />
                    )}
                    <span>
                      {proposingPatch ? "正在分析…" : "按此对话修正本句"}
                    </span>
                  </button>
                )}
              </div>
            </div>
          )}
        <div className="mb-2 flex items-center justify-between gap-2">
          <span
            className="inline-flex items-center gap-1 text-[11px] text-muted-foreground"
            title="需要背景、时效性事实或来源核实时联网检索；纯语法问题保持离线以节省额度"
          >
            <Globe className="size-3" />
            联网检索
          </span>
          <Segmented<WebSearchMode>
            label="联网检索模式"
            value={aiWebSearchMode}
            onChange={setAiWebSearchMode}
            ocidPrefix="ai.web_search"
            options={[
              { value: "auto", label: "自动" },
              { value: "on", label: "强制" },
              { value: "off", label: "关闭" },
            ]}
          />
        </div>
        <form
          className="flex items-end gap-1.5 rounded-md border bg-background px-2.5 py-1.5 focus-within:border-ring/60"
          onSubmit={(e) => {
            e.preventDefault();
            if (isStreaming || !cue) return;
            send(aiDraft);
          }}
        >
          <label htmlFor="ai-input" className="sr-only">
            输入问题
          </label>
          <textarea
            ref={(el) => {
              inputRef.current = el;
              if (el) {
                el.style.height = "auto";
                el.style.height = `${Math.min(120, Math.max(24, el.scrollHeight))}px`;
              }
            }}
            id="ai-input"
            rows={1}
            value={aiDraft}
            disabled={!cue}
            onChange={(e) => {
              setAiDraft(e.target.value);
              e.currentTarget.style.height = "auto";
              e.currentTarget.style.height = `${Math.min(120, Math.max(24, e.currentTarget.scrollHeight))}px`;
            }}
            onKeyDown={(e) => {
              if (e.key === "Tab" && !aiDraft && cue) {
                e.preventDefault();
                setAiDraft(prefillSuggestion);
                return;
              }
              if (
                e.key === "Enter" &&
                !e.shiftKey &&
                !e.nativeEvent.isComposing
              ) {
                e.preventDefault();
                if (!isStreaming && cue && aiDraft.trim()) {
                  send(aiDraft);
                }
                return;
              }
              if (e.key === "Escape") {
                e.currentTarget.blur();
              }
            }}
            placeholder={
              cue
                ? embedded
                  ? prefillSuggestion
                  : `${prefillSuggestion}（Enter 发送，Shift+Enter 换行）`
                : "载入片源后可提问"
            }
            autoComplete="off"
            data-ocid="ai.question.input"
            className="max-h-[120px] min-h-[24px] min-w-0 flex-1 resize-none overflow-y-auto bg-transparent py-0.5 text-xs leading-relaxed text-foreground placeholder:text-muted-foreground/65 focus:outline-none disabled:opacity-40 scrollbar-thin"
          />
          {!aiDraft && cue && (
            <kbd
              title="按 Tab 填入词条前缀"
              className="mb-0.5 shrink-0 rounded border border-border/70 px-1 py-0.5 font-mono text-[10px] text-muted-foreground/70"
            >
              Tab
            </kbd>
          )}
          <button
            type="submit"
            aria-label="发送"
            disabled={!aiDraft.trim() || isStreaming || !cue}
            data-ocid="ai.send.submit_button"
            className="mb-0.5 flex size-6 shrink-0 items-center justify-center rounded-sm bg-secondary text-foreground transition-smooth hover:bg-muted disabled:opacity-40"
          >
            <ArrowUp className="size-3.5" />
          </button>
        </form>
      </div>
    </aside>
  );
}
