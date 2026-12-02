import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  hasKanjiText,
  katakanaToHiragana,
  normalizeReadingInput,
} from "@/lib/romaji";
import { formatOffset } from "@/lib/source";
import { cueIndexAt, formatMs } from "@/lib/time";
import { cn } from "@/lib/utils";
import { bookmarkKey, useSession } from "@/store/useSession";
import type { RubyToken } from "@/types/echo";
import {
  Bookmark,
  BookmarkCheck,
  Check,
  Copy,
  Link2,
  MessageCircle,
  Pencil,
  RefreshCw,
  Scissors,
  X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { TokenText } from "./TokenText";

export function SubtitleBand() {
  const sessionId = useSession((s) => s.sessionId);
  const mediaUrl = useSession((s) => s.mediaUrl);
  const data = useSession((s) => s.data);
  const currentTime = useSession((s) => s.currentTime);
  const blind = useSession((s) => s.blind);
  const furigana = useSession((s) => s.furigana);
  const showTranslation = useSession((s) => s.showTranslation);
  const autoPauseWindow = useSession((s) => s.autoPauseWindow);
  const recomputingCueIdx = useSession((s) => s.recomputingCueIdx);
  const recomputeCue = useSession((s) => s.recomputeCue);
  const clearSelection = useSession((s) => s.clearSelection);
  const prefillAskInput = useSession((s) => s.prefillAskInput);
  const nudgeSubtitleOffset = useSession((s) => s.nudgeSubtitleOffset);
  const bookmarks = useSession((s) => s.bookmarks);
  const toggleBookmark = useSession((s) => s.toggleBookmark);
  const directUpdateCue = useSession((s) => s.directUpdateCue);
  const openSourceDialog = useSession((s) => s.openSourceDialog);

  const [reveal, setReveal] = useState(false);
  const [copied, setCopied] = useState(false);
  const [rubyEditOpen, setRubyEditOpen] = useState(false);
  const [draftTokens, setDraftTokens] = useState<RubyToken[]>([]);
  const [editingTrans, setEditingTrans] = useState(false);
  const [transDraft, setTransDraft] = useState("");
  const downAt = useRef(0);

  const cues = data.cues;
  const activePos = Math.max(0, cueIndexAt(cues, currentTime));
  const cue = cues[activePos];

  useEffect(() => {
    setEditingTrans(false);
    setRubyEditOpen(false);
  }, [cue?.index]);

  if (!cue) {
    const hasActiveVideo = Boolean(sessionId || mediaUrl);
    return (
      <section
        className="shrink-0 px-5 pb-4 pt-3 seam-t lg:px-7 dark:bg-background"
        aria-label="当前句"
        data-ocid="subtitle.panel"
      >
        {hasActiveVideo ? (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-muted-foreground">
              当前片源未获取到可交互软字幕轨（如画面烧录硬字幕或生肉片源）
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                data-ocid="subtitle.empty.import_sub.button"
                onClick={() => openSourceDialog("subtitle")}
                className="h-7 rounded-md border px-2.5 text-xs text-foreground transition-smooth hover:bg-secondary"
              >
                导入外部字幕
              </button>
              <button
                type="button"
                data-ocid="subtitle.empty.recognize.button"
                onClick={() => openSourceDialog("recognize")}
                className="h-7 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted"
              >
                无字幕语音识别
              </button>
            </div>
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">暂无字幕</p>
        )}
      </section>
    );
  }

  const veiled = blind && !reveal;
  const isJa = data.language === "ja";
  const isRecomputing = recomputingCueIdx === cue.index;
  const currentOffsetMs = data.time_offset_ms ?? 0;
  const sentenceBookmarked = Boolean(
    bookmarks[bookmarkKey(data.language, cue.text)],
  );

  const handleRubyPopoverChange = (nextOpen: boolean) => {
    if (nextOpen) {
      const baseTokens =
        cue.tokens.length > 0
          ? cue.tokens.map((t) => ({
              surface: t.surface,
              reading: t.reading ?? "",
            }))
          : [{ surface: cue.text, reading: "" }];
      setDraftTokens(baseTokens);
    }
    setRubyEditOpen(nextOpen);
  };

  const mergeDraftTokensAt = (idx: number) => {
    setDraftTokens((prev) => {
      if (idx < 0 || idx >= prev.length - 1) return prev;
      const t1 = prev[idx];
      const t2 = prev[idx + 1];
      const mergedSurface = t1.surface + t2.surface;
      const mergedReading = hasKanjiText(mergedSurface)
        ? (t1.reading || katakanaToHiragana(t1.surface)) +
          (t2.reading || katakanaToHiragana(t2.surface))
        : "";
      const next = [...prev];
      next.splice(idx, 2, { surface: mergedSurface, reading: mergedReading });
      return next;
    });
  };

  const splitDraftTokenAt = (idx: number) => {
    setDraftTokens((prev) => {
      const target = prev[idx];
      if (!target) return prev;
      const chars = Array.from(target.surface);
      if (chars.length < 2) return prev;
      const parts: RubyToken[] = chars.map((ch) => ({
        surface: ch,
        reading: "",
      }));
      const next = [...prev];
      next.splice(idx, 1, ...parts);
      return next;
    });
  };

  const saveRubyEdits = () => {
    const normalizedDraftTokens = draftTokens
      .filter((t) => t.surface.length > 0)
      .map((t) => ({
        surface: t.surface,
        reading: hasKanjiText(t.surface)
          ? normalizeReadingInput(t.reading)
          : "",
      }));
    setRubyEditOpen(false);
    void directUpdateCue(
      cue.index,
      { tokens: normalizedDraftTokens, source_label: "manual_tokens" },
      { successMessage: "已更新分词与注音" },
    );
  };

  const saveTranslationEdit = () => {
    setEditingTrans(false);
    const nextTrans = transDraft.trim();
    if (nextTrans === (cue.translation ?? "").trim()) return;
    void directUpdateCue(
      cue.index,
      { translation: nextTrans, source_label: "manual_translation" },
      { successMessage: "已更新中文译文" },
    );
  };

  const pauseProgressPct =
    autoPauseWindow && autoPauseWindow.durationSec > 0
      ? Math.max(
          0,
          Math.min(
            100,
            (autoPauseWindow.remainingSec / autoPauseWindow.durationSec) * 100,
          ),
        )
      : 0;

  const copyLine = () => {
    void navigator.clipboard?.writeText(cue.text).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1200);
    });
  };

  const askWholeLine = () => {
    clearSelection();
    prefillAskInput(null);
  };

  return (
    <section
      className={cn(
        "shrink-0 px-5 pb-4 pt-1.5 seam-t lg:px-7 dark:bg-background",
        blind && "cursor-pointer select-none",
      )}
      aria-label="当前句"
      data-ocid="subtitle.panel"
      onPointerDown={() => {
        if (!blind) return;
        downAt.current = performance.now();
        setReveal(true);
      }}
      onPointerUp={() => {
        if (blind && performance.now() - downAt.current > 250) setReveal(false);
      }}
      onPointerLeave={() => setReveal(false)}
    >
      {/* Top toolbar lifted closer to top seam with generous breathing space below before furigana */}
      <div className="mb-3.5 flex flex-wrap items-center gap-2 font-mono text-[11px] text-muted-foreground lg:mb-4">
        <span className="tabular">{formatMs(cue.start_ms)}</span>
        {cue.speaker && (
          <>
            <span aria-hidden>·</span>
            <span>{cue.speaker}</span>
          </>
        )}

        <Popover>
          <PopoverTrigger asChild>
            <button
              type="button"
              onPointerDown={(e) => e.stopPropagation()}
              className={cn(
                "rounded px-1.5 py-0.5 font-mono text-[11px] tabular transition-smooth hover:bg-secondary hover:text-foreground",
                currentOffsetMs !== 0
                  ? "bg-primary/10 text-primary"
                  : "text-muted-foreground/70",
              )}
              title="点击实时微调当前字幕时间轴偏移"
            >
              {currentOffsetMs !== 0
                ? `偏移 ${formatOffset(currentOffsetMs)}`
                : "±偏移"}
            </button>
          </PopoverTrigger>
          <PopoverContent align="start" className="w-auto p-2.5">
            <div className="flex items-center gap-1 font-mono text-xs tabular">
              {[-1000, -200, -50].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => void nudgeSubtitleOffset(d)}
                  className="h-7 rounded border px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                >
                  {d / 1000}s
                </button>
              ))}
              <span className="min-w-[64px] px-2 text-center text-foreground">
                {formatOffset(currentOffsetMs)}
              </span>
              {[50, 200, 1000].map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => void nudgeSubtitleOffset(d)}
                  className="h-7 rounded border px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                >
                  +{d / 1000}s
                </button>
              ))}
              {currentOffsetMs !== 0 && (
                <button
                  type="button"
                  onClick={() => void nudgeSubtitleOffset(-currentOffsetMs)}
                  className="ml-1 h-7 rounded px-2 font-body text-[11px] text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                >
                  归零
                </button>
              )}
            </div>
          </PopoverContent>
        </Popover>

        <div className="ml-auto flex items-center gap-1.5">
          {autoPauseWindow && (
            <span
              className="mr-1.5 flex items-center gap-1.5 text-primary animate-fade-in"
              data-ocid="subtitle.autopause.state"
            >
              <span className="h-0.5 w-14 overflow-hidden rounded-full bg-border">
                <span
                  className="block h-full bg-primary transition-[width] duration-75 ease-linear"
                  style={{ width: `${pauseProgressPct}%` }}
                />
              </span>
            </span>
          )}

          {blind && (
            <span className="mr-1" data-ocid="subtitle.blind.state">
              {reveal ? "松开隐藏" : "按住查看"}
            </span>
          )}

          <button
            type="button"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation();
              toggleBookmark({
                surface: cue.text,
                reading: "",
                meaning: cue.translation,
                cueText: cue.text,
              });
            }}
            className={cn(
              "inline-flex h-6 items-center gap-1 rounded px-1.5 font-body text-[11px] transition-smooth hover:bg-secondary",
              sentenceBookmarked
                ? "text-primary"
                : "text-muted-foreground/75 hover:text-foreground",
            )}
            title={sentenceBookmarked ? "取消收藏整句" : "收藏本句台词"}
            data-ocid="subtitle.bookmark.button"
          >
            {sentenceBookmarked ? (
              <BookmarkCheck className="size-3" />
            ) : (
              <Bookmark className="size-3" />
            )}
            <span>{sentenceBookmarked ? "已藏" : "收藏"}</span>
          </button>

          <button
            type="button"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation();
              copyLine();
            }}
            className="inline-flex h-6 items-center gap-1 rounded px-1.5 font-body text-[11px] text-muted-foreground/75 transition-smooth hover:bg-secondary hover:text-foreground"
            title="复制本句台词文本"
          >
            {copied ? (
              <Check className="size-3 text-primary" />
            ) : (
              <Copy className="size-3" />
            )}
            <span>{copied ? "已复制" : "复制"}</span>
          </button>

          <button
            type="button"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation();
              askWholeLine();
            }}
            className="inline-flex h-6 items-center gap-1 rounded px-1.5 font-body text-[11px] text-muted-foreground/75 transition-smooth hover:bg-secondary hover:text-foreground"
            title="追问整句台词"
          >
            <MessageCircle className="size-3" />
            <span>追问整句</span>
          </button>

          {isJa && (
            <Popover open={rubyEditOpen} onOpenChange={handleRubyPopoverChange}>
              <PopoverTrigger asChild>
                <button
                  type="button"
                  onPointerDown={(e) => e.stopPropagation()}
                  className="inline-flex h-6 items-center gap-1 rounded px-1.5 font-body text-[11px] text-muted-foreground/75 transition-smooth hover:bg-secondary hover:text-foreground"
                  title="手动合并/拆分分词与修改汉字假名（支持罗马音输入）"
                  data-ocid="subtitle.ruby_edit.button"
                >
                  <Pencil className="size-3" />
                  <span>分词/注音</span>
                </button>
              </PopoverTrigger>
              <PopoverContent
                align="end"
                className="w-[340px] max-w-[92vw] p-3"
                onPointerDown={(e) => e.stopPropagation()}
                onKeyDown={(e) => e.stopPropagation()}
              >
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    saveRubyEdits();
                  }}
                  className="space-y-2.5"
                >
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                    <span>点击合并相邻词、拆分或改汉字读音</span>
                    <button
                      type="submit"
                      className="rounded bg-primary px-2 py-0.5 text-[11px] font-medium text-primary-foreground hover:opacity-90"
                    >
                      保存
                    </button>
                  </div>
                  <div className="max-h-64 overflow-y-auto scrollbar-thin pr-0.5">
                    <div className="flex flex-wrap items-end gap-y-2">
                      {draftTokens.map((tok, idx) => {
                        const isKanji = hasKanjiText(tok.surface);
                        const canSplit = Array.from(tok.surface).length >= 2;
                        const previewHira = normalizeReadingInput(tok.reading);
                        return (
                          <div
                            key={`${cue.index}-dt-${idx}`}
                            className="flex items-end"
                          >
                            <div className="flex flex-col items-center rounded border bg-background/70 px-1.5 py-1">
                              {isKanji && (
                                <div className="mb-1 flex items-center gap-1">
                                  <input
                                    type="text"
                                    value={tok.reading}
                                    onChange={(e) => {
                                      const val = e.target.value;
                                      setDraftTokens((prev) =>
                                        prev.map((item, i) =>
                                          i === idx
                                            ? { ...item, reading: val }
                                            : item,
                                        ),
                                      );
                                    }}
                                    placeholder="假名/罗马音"
                                    className="h-5 w-16 rounded border bg-background px-1 text-center text-[10px] text-foreground focus:border-ring/70 focus:outline-none"
                                  />
                                </div>
                              )}
                              {isKanji &&
                                /[a-z]/i.test(tok.reading) &&
                                previewHira && (
                                  <span
                                    lang="ja"
                                    className="mb-0.5 text-[10px] text-primary"
                                  >
                                    {previewHira}
                                  </span>
                                )}
                              <div className="flex items-center gap-1">
                                <span
                                  lang="ja"
                                  className="font-display text-sm text-foreground"
                                >
                                  {tok.surface}
                                </span>
                                {canSplit && (
                                  <button
                                    type="button"
                                    onClick={() => splitDraftTokenAt(idx)}
                                    title="拆分为单字"
                                    className="rounded p-0.5 text-muted-foreground/70 transition-smooth hover:bg-secondary hover:text-foreground"
                                  >
                                    <Scissors className="size-2.5" />
                                  </button>
                                )}
                              </div>
                            </div>

                            {idx < draftTokens.length - 1 && (
                              <button
                                type="button"
                                onClick={() => mergeDraftTokensAt(idx)}
                                title="合并相邻分词"
                                className="mx-0.5 mb-1.5 flex size-5 shrink-0 items-center justify-center rounded-full border border-dashed border-border/80 text-muted-foreground/80 transition-smooth hover:border-primary hover:bg-primary/10 hover:text-primary"
                              >
                                <Link2 className="size-2.5" />
                              </button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                </form>
              </PopoverContent>
            </Popover>
          )}

          <button
            type="button"
            disabled={isRecomputing}
            data-ocid="subtitle.recompute.button"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation();
              void recomputeCue(cue.index);
            }}
            className="inline-flex h-6 items-center gap-1 rounded px-1.5 font-body text-[11px] text-muted-foreground/75 transition-smooth hover:bg-secondary hover:text-foreground disabled:opacity-40"
            title="结合前后语境重新校准本句读音与短语"
          >
            <RefreshCw
              className={cn("size-3", isRecomputing && "animate-spin text-primary")}
            />
            <span>{isRecomputing ? "重算中" : "重算本句"}</span>
          </button>
        </div>
      </div>

      <div
        key={`${cue.index}-${cue.line_hash ?? ""}`}
        data-selection-zone="subtitle"
        className="animate-line-in"
      >
        <p
          lang={data.language}
          className={cn(
            "font-display text-2xl leading-[1.9] text-foreground transition-smooth lg:text-3xl xl:text-4xl xl:leading-[1.85]",
            !furigana && "hide-ruby",
            veiled && "veil",
          )}
          data-ocid="subtitle.original"
        >
          <TokenText
            cue={cue}
            language={data.language}
            interactive={!veiled}
            showRuby={isJa}
          />
        </p>
        {showTranslation &&
          (editingTrans ? (
            <form
              className="mt-1.5 flex items-center gap-1.5"
              onPointerDown={(e) => e.stopPropagation()}
              onSubmit={(e) => {
                e.preventDefault();
                saveTranslationEdit();
              }}
            >
              <input
                type="text"
                autoFocus
                value={transDraft}
                onChange={(e) => setTransDraft(e.target.value)}
                onPointerDown={(e) => e.stopPropagation()}
                onKeyDown={(e) => {
                  e.stopPropagation();
                  if (e.key === "Escape") {
                    e.preventDefault();
                    setEditingTrans(false);
                  }
                }}
                placeholder="输入中文译文…"
                data-ocid="subtitle.translation.input"
                className="h-7 min-w-0 flex-1 rounded border bg-background px-2 text-sm text-foreground focus:border-ring/70 focus:outline-none"
              />
              <button
                type="submit"
                className="inline-flex h-7 items-center gap-1 rounded bg-primary px-2 text-xs font-medium text-primary-foreground hover:opacity-90"
              >
                <Check className="size-3" />
                <span>保存</span>
              </button>
              <button
                type="button"
                onClick={() => setEditingTrans(false)}
                className="inline-flex h-7 items-center justify-center rounded border px-1.5 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground"
                aria-label="取消编辑译文"
              >
                <X className="size-3" />
              </button>
            </form>
          ) : cue.translation ? (
            <div className="group mt-1.5 flex items-center gap-1.5">
              <p
                role="button"
                tabIndex={0}
                title="点击直接修改中文译文"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  setTransDraft(cue.translation);
                  setEditingTrans(true);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    e.stopPropagation();
                    setTransDraft(cue.translation);
                    setEditingTrans(true);
                  }
                }}
                className={cn(
                  "cursor-text rounded px-0.5 text-base text-muted-foreground transition-smooth hover:bg-secondary/60 hover:text-foreground",
                  veiled && "veil",
                )}
                data-ocid="subtitle.translation"
              >
                {cue.translation}
              </p>
              <button
                type="button"
                aria-label="编辑中文译文"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  setTransDraft(cue.translation);
                  setEditingTrans(true);
                }}
                className="rounded p-1 text-muted-foreground/60 opacity-0 transition-smooth hover:bg-secondary hover:text-foreground group-hover:opacity-100"
              >
                <Pencil className="size-3" />
              </button>
            </div>
          ) : (
            <button
              type="button"
              onPointerDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation();
                setTransDraft("");
                setEditingTrans(true);
              }}
              className="mt-1.5 inline-flex items-center gap-1 rounded px-1 py-0.5 text-xs text-muted-foreground/65 transition-smooth hover:bg-secondary hover:text-foreground"
              data-ocid="subtitle.translation.add_button"
            >
              <Pencil className="size-3" />
              <span>+ 添加中文译文</span>
            </button>
          ))}
      </div>
    </section>
  );
}
