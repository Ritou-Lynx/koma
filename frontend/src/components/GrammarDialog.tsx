import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { echoApi } from "@/lib/api";
import { speak } from "@/lib/speech";
import { formatMs } from "@/lib/time";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import type {
  GrammarClusterDetail,
  GrammarClusterSummary,
  GrammarCorpusMatch,
  GrammarMastery,
  GrammarPracticeItem,
} from "@/types/echo";
import {
  Loader2,
  Maximize2,
  Minimize2,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Search,
  Sparkles,
  Target,
  Volume2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { MarkdownText } from "./MarkdownText";

const LEVELS = ["ALL", "N5", "N4", "N3", "N2", "N1"] as const;
const MASTERY_OPTS: GrammarMastery[] = ["未学", "模糊", "掌握"];

function GrammarBody({
  onClose,
  fullscreen,
  onToggleFullscreen,
}: {
  onClose: () => void;
  fullscreen: boolean;
  onToggleFullscreen: () => void;
}) {
  const rate = useSession((s) => s.rate);
  const [sidebarOpen, setSidebarOpen] = useState(true);

  const [clusters, setClusters] = useState<GrammarClusterSummary[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [level, setLevel] = useState<string>("ALL");

  const [activeId, setActiveId] = useState<string | null>(null);
  const [detail, setDetail] = useState<GrammarClusterDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [noteDraft, setNoteDraft] = useState("");
  const [savingProg, setSavingProg] = useState(false);

  const [practiceItems, setPracticeItems] = useState<GrammarPracticeItem[]>([]);
  const [practicing, setPracticing] = useState(false);
  const [pickedOption, setPickedOption] = useState<Record<number, string>>({});
  const [revealedAnswer, setRevealedAnswer] = useState<Record<number, boolean>>(
    {},
  );

  useEffect(() => {
    let cancelled = false;
    setListLoading(true);
    echoApi
      .listGrammarClusters({
        q: query.trim() || undefined,
        level: level === "ALL" ? undefined : level,
      })
      .then((res) => {
        if (cancelled) return;
        setClusters(res);
        if (
          res.length > 0 &&
          (!activeId || !res.some((c) => c.cluster_id === activeId))
        ) {
          setActiveId(res[0].cluster_id);
        }
      })
      .catch(() => {
        if (!cancelled) setClusters([]);
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [query, level]);

  useEffect(() => {
    if (!activeId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    setPracticeItems([]);
    setPickedOption({});
    setRevealedAnswer({});
    echoApi
      .getGrammarCluster(activeId)
      .then((res) => {
        if (cancelled) return;
        setDetail(res);
        setNoteDraft(res.note || "");
      })
      .catch((err) => {
        if (!cancelled) {
          toast.error(err instanceof Error ? err.message : "加载失败");
        }
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeId]);

  const syncUpdatedDetail = (updated: GrammarClusterDetail) => {
    setDetail(updated);
    setClusters((prev) =>
      prev.map((c) =>
        c.cluster_id === updated.cluster_id
          ? {
              ...c,
              mastery: updated.mastery,
              weak_sub_items: updated.weak_sub_items,
              note: updated.note,
              updated_at: updated.updated_at,
            }
          : c,
      ),
    );
  };

  const toggleWeakSubItem = async (subId: string) => {
    if (!detail) return;
    const exists = detail.weak_sub_items.includes(subId);
    const nextWeak = exists
      ? detail.weak_sub_items.filter((x) => x !== subId)
      : [...detail.weak_sub_items, subId];
    setSavingProg(true);
    try {
      const updated = await echoApi.updateGrammarProgress(detail.cluster_id, {
        weak_sub_items: nextWeak,
      });
      syncUpdatedDetail(updated);
    } catch {
      toast.error("保存失败");
    } finally {
      setSavingProg(false);
    }
  };

  const handleMasteryChange = async (m: GrammarMastery) => {
    if (!detail || detail.mastery === m) return;
    setSavingProg(true);
    try {
      const updated = await echoApi.updateGrammarProgress(detail.cluster_id, {
        mastery: m,
        note: noteDraft,
      });
      syncUpdatedDetail(updated);
    } catch {
      toast.error("保存失败");
    } finally {
      setSavingProg(false);
    }
  };

  const commitNoteIfChanged = async () => {
    if (!detail || noteDraft.trim() === (detail.note || "").trim()) return;
    setSavingProg(true);
    try {
      const updated = await echoApi.updateGrammarProgress(detail.cluster_id, {
        note: noteDraft,
      });
      syncUpdatedDetail(updated);
    } catch {
      // ignore
    } finally {
      setSavingProg(false);
    }
  };

  const handleSetTodayFocus = async () => {
    if (!detail) return;
    setSavingProg(true);
    try {
      const updated = await echoApi.updateGrammarProgress(detail.cluster_id, {
        note: noteDraft,
        set_as_today_focus: true,
        write_to_inbox: true,
      });
      syncUpdatedDetail(updated);

      const weakLabels = detail.sub_items
        .filter((s) => updated.weak_sub_items.includes(s.id))
        .map((s) => s.label);
      const focusPrompt = [
        `今天学习日语语法：《${detail.title}》`,
        weakLabels.length > 0
          ? `只练以下易错项：\n${weakLabels.map((l) => `- ${l}`).join("\n")}`
          : "请围绕特殊变形与近义边界出对比题。",
      ].join("\n");

      try {
        await navigator.clipboard.writeText(focusPrompt);
        toast.success("已设为今日重点并复制指令");
      } catch {
        toast.success("已设为今日重点");
      }
    } catch {
      toast.error("操作失败");
    } finally {
      setSavingProg(false);
    }
  };

  const handleGeneratePractice = async () => {
    if (!detail) return;
    setPracticing(true);
    setPickedOption({});
    setRevealedAnswer({});
    try {
      const res = await echoApi.generateGrammarPractice(detail.cluster_id, {
        weak_sub_items: detail.weak_sub_items,
        focus_instruction: noteDraft,
        count: 3,
      });
      setPracticeItems(res.items);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "出题失败");
    } finally {
      setPracticing(false);
    }
  };

  const handleJumpToEpisode = async (match: GrammarCorpusMatch) => {
    try {
      const sessionDetail = await echoApi.getSession(match.session_id);
      useSession.getState().applySessionDetail(sessionDetail);
      window.setTimeout(() => {
        useSession.getState().gotoCue(match.cue_index);
      }, 60);
      onClose();
    } catch {
      toast.error("无法打开该剧集");
    }
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      {/* Minimal header matching NotebookDialog */}
      <header className="flex h-14 shrink-0 items-center justify-between gap-4 seam-b px-5">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setSidebarOpen((v) => !v)}
            aria-label={sidebarOpen ? "收起列表" : "展开列表"}
            title={sidebarOpen ? "收起列表" : "展开列表"}
            data-ocid="grammar.sidebar.toggle"
            className="grid size-8 place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground"
          >
            {sidebarOpen ? (
              <PanelLeftClose className="size-4" />
            ) : (
              <PanelLeftOpen className="size-4" />
            )}
          </button>

          <DialogTitle className="font-display text-lg font-medium tracking-wide text-foreground">
            语法
          </DialogTitle>
          <DialogDescription className="sr-only">
            日语语法对照表与练习
          </DialogDescription>

          <div className="inline-flex rounded-md bg-secondary/70 p-0.5 text-xs">
            {LEVELS.map((lv) => (
              <button
                key={lv}
                type="button"
                onClick={() => setLevel(lv)}
                className={cn(
                  "rounded px-2.5 py-1 transition-smooth",
                  level === lv
                    ? "bg-background text-foreground shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {lv === "ALL" ? "全部" : lv}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <div className="relative mr-1 w-40 sm:w-52">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索…"
              className="h-8 w-full rounded-md border bg-background pl-8 pr-2.5 text-xs text-foreground placeholder:text-muted-foreground/55 focus:border-ring/70 focus:outline-none"
            />
          </div>

          <button
            type="button"
            onClick={onToggleFullscreen}
            aria-label={fullscreen ? "退出全屏" : "全屏"}
            title={fullscreen ? "退出全屏" : "全屏"}
            data-ocid="grammar.fullscreen.toggle"
            className="grid size-8 place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground"
          >
            {fullscreen ? (
              <Minimize2 className="size-4" />
            ) : (
              <Maximize2 className="size-4" />
            )}
          </button>

          <DialogClose
            className="grid size-8 place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
            aria-label="关闭"
          >
            <X className="size-4" />
          </DialogClose>
        </div>
      </header>

      {/* Clean two-pane body */}
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        {/* Sidebar: collapsible */}
        {sidebarOpen && (
          <aside className="w-full shrink-0 overflow-y-auto scrollbar-thin seam-b p-2 md:w-60 md:border-r md:border-border/60 md:border-b-0">
          {listLoading ? (
            <div className="flex items-center justify-center py-8 text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
            </div>
          ) : clusters.length === 0 ? (
            <p className="px-3 py-6 text-center text-xs text-muted-foreground">
              无匹配条目
            </p>
          ) : (
            clusters.map((item) => {
              const active = item.cluster_id === activeId;
              const hasMark =
                item.mastery === "模糊" || item.weak_sub_items.length > 0;
              return (
                <button
                  key={item.cluster_id}
                  type="button"
                  onClick={() => setActiveId(item.cluster_id)}
                  className={cn(
                    "mb-0.5 flex w-full items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-xs transition-smooth",
                    active
                      ? "bg-secondary text-foreground font-medium"
                      : "text-muted-foreground hover:bg-secondary/50 hover:text-foreground",
                  )}
                >
                  <span className="truncate">{item.title}</span>
                  <span className="flex shrink-0 items-center gap-1.5">
                    {hasMark && (
                      <span className="size-1.5 rounded-full bg-primary" />
                    )}
                    <span className="font-mono text-[10px] opacity-70">
                      {item.level}
                    </span>
                  </span>
                </button>
              );
            })
          )}
          </aside>
        )}

        {/* Main reading & practice sheet: spacious, adapts width in fullscreen */}
        <main className="min-h-0 min-w-0 flex-1 overflow-y-auto scrollbar-thin px-7 py-6">
          {detailLoading || !detail ? (
            <div className="flex h-40 items-center justify-center text-muted-foreground">
              {detailLoading && <Loader2 className="size-4 animate-spin" />}
            </div>
          ) : (
            <div
              className={cn(
                "mx-auto space-y-8 pb-6",
                fullscreen ? "max-w-5xl" : "max-w-3xl",
              )}
            >
              {/* Clean title + controls */}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="font-display text-xl font-medium text-foreground">
                  {detail.title}
                </h2>

                <div className="flex items-center gap-2">
                  <div className="inline-flex rounded-md bg-secondary/70 p-0.5 text-xs">
                    {MASTERY_OPTS.map((m) => (
                      <button
                        key={m}
                        type="button"
                        disabled={savingProg}
                        onClick={() => void handleMasteryChange(m)}
                        className={cn(
                          "rounded px-2.5 py-1 transition-smooth",
                          detail.mastery === m
                            ? "bg-background text-foreground shadow-xs"
                            : "text-muted-foreground hover:text-foreground",
                        )}
                      >
                        {m}
                      </button>
                    ))}
                  </div>

                  <button
                    type="button"
                    disabled={savingProg}
                    onClick={() => void handleSetTodayFocus()}
                    className="inline-flex h-7 items-center gap-1.5 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted"
                  >
                    <Target className="size-3.5 text-primary" />
                    <span>今日重点</span>
                  </button>
                </div>
              </div>

              {/* Reference tables directly on canvas */}
              <MarkdownText
                text={detail.markdown_body}
                className="space-y-4"
              />

              {/* Weak points + on-demand quiz trigger */}
              {detail.sub_items.length > 0 && (
                <section className="space-y-3 seam-t pt-6">
                  <div className="flex items-center justify-between">
                    <h3 className="text-xs font-medium text-muted-foreground">
                      易混点
                    </h3>
                    <button
                      type="button"
                      disabled={practicing}
                      onClick={() => void handleGeneratePractice()}
                      className="inline-flex h-7 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-50"
                    >
                      {practicing ? (
                        <Loader2 className="size-3 animate-spin" />
                      ) : (
                        <Sparkles className="size-3" />
                      )}
                      <span>
                        {practicing
                          ? "出题中…"
                          : practiceItems.length > 0
                            ? "换一组"
                            : "出题"}
                      </span>
                    </button>
                  </div>

                  <div className="space-y-1">
                    {detail.sub_items.map((sub) => {
                      const checked = detail.weak_sub_items.includes(sub.id);
                      return (
                        <label
                          key={sub.id}
                          className={cn(
                            "flex cursor-pointer items-center gap-2.5 rounded-md px-2.5 py-1.5 text-xs transition-smooth",
                            checked
                              ? "bg-primary/8 text-foreground"
                              : "text-foreground/80 hover:bg-secondary/40",
                          )}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => void toggleWeakSubItem(sub.id)}
                            className="accent-primary"
                          />
                          <span className="leading-relaxed">{sub.label}</span>
                        </label>
                      );
                    })}
                  </div>

                  <input
                    type="text"
                    value={noteDraft}
                    onChange={(e) => setNoteDraft(e.target.value)}
                    onBlur={() => void commitNoteIfChanged()}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.currentTarget.blur();
                      }
                    }}
                    placeholder="备注…"
                    className="mt-1 h-8 w-full rounded-md border bg-background px-3 text-xs text-foreground placeholder:text-muted-foreground/50 focus:border-ring/70 focus:outline-none"
                  />
                </section>
              )}

              {/* Practice items: only visible after clicking 出题 */}
              {practiceItems.length > 0 && (
                <section className="space-y-4 seam-t pt-6">
                  {practiceItems.map((item, idx) => {
                    const picked = pickedOption[idx];
                    const revealed = Boolean(revealedAnswer[idx]);
                    return (
                      <div key={idx} className="space-y-2.5 text-xs">
                        <p className="text-[13px] font-medium leading-relaxed text-foreground">
                          {idx + 1}. {item.question}
                        </p>

                        {item.options.length > 0 && (
                          <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                            {item.options.map((opt) => {
                              const isChosen = picked === opt;
                              const isCorrectOpt =
                                revealed &&
                                item.answer.slice(0, 2).trim() ===
                                  opt.slice(0, 2).trim();
                              return (
                                <button
                                  key={opt}
                                  type="button"
                                  onClick={() => {
                                    setPickedOption((p) => ({
                                      ...p,
                                      [idx]: opt,
                                    }));
                                    setRevealedAnswer((r) => ({
                                      ...r,
                                      [idx]: true,
                                    }));
                                  }}
                                  className={cn(
                                    "rounded-md border px-3 py-2 text-left text-xs transition-smooth",
                                    isCorrectOpt
                                      ? "border-primary bg-primary/10 font-medium text-foreground"
                                      : isChosen
                                        ? "border-foreground/40 bg-secondary text-foreground"
                                        : "bg-background text-foreground/90 hover:bg-secondary/40",
                                  )}
                                >
                                  {opt}
                                </button>
                              );
                            })}
                          </div>
                        )}

                        {!revealed ? (
                          <button
                            type="button"
                            onClick={() =>
                              setRevealedAnswer((r) => ({ ...r, [idx]: true }))
                            }
                            className="text-xs text-muted-foreground hover:text-foreground"
                          >
                            看答案
                          </button>
                        ) : (
                          <p className="rounded-md bg-secondary/40 px-3 py-2 text-xs leading-relaxed text-muted-foreground">
                            <span className="font-medium text-foreground">
                              {item.answer}
                            </span>
                            {item.explanation ? ` — ${item.explanation}` : ""}
                          </p>
                        )}
                      </div>
                    );
                  })}
                </section>
              )}

              {/* Corpus matches: completely hidden when empty */}
              {detail.corpus_matches.length > 0 && (
                <section className="space-y-2.5 seam-t pt-6">
                  <h3 className="text-xs font-medium text-muted-foreground">
                    剧集例句
                  </h3>
                  <div className="divide-y divide-border/50">
                    {detail.corpus_matches.map((m, mi) => (
                      <div
                        key={`${m.session_id}-${m.cue_index}-${mi}`}
                        className="flex items-center justify-between gap-3 py-2.5"
                      >
                        <div className="min-w-0 flex-1">
                          <p
                            lang="ja"
                            className="font-display text-sm text-foreground"
                          >
                            {m.text}
                          </p>
                          <p className="mt-0.5 truncate text-xs text-muted-foreground">
                            {m.episode_title} · {formatMs(m.start_ms)}
                            {m.translation ? ` · ${m.translation}` : ""}
                          </p>
                        </div>

                        <div className="flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            aria-label="朗读"
                            onClick={() => void speak(m.text, "ja", rate)}
                            className="flex size-7 items-center justify-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground"
                          >
                            <Volume2 className="size-3.5" />
                          </button>
                          <button
                            type="button"
                            aria-label="跳转原剧"
                            onClick={() => void handleJumpToEpisode(m)}
                            className="flex size-7 items-center justify-center rounded text-muted-foreground hover:bg-secondary hover:text-primary"
                          >
                            <Play className="size-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              )}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

export function GrammarDialog() {
  const open = useSession((s) => s.grammarOpen);
  const setOpen = useSession((s) => s.setOpen);
  const [fullscreen, setFullscreen] = useState(false);

  return (
    <Dialog open={open} onOpenChange={(v) => setOpen("grammarOpen", v)}>
      <DialogContent
        showCloseButton={false}
        className={cn(
          "source-dialog flex flex-col gap-0 overflow-hidden border-0 p-0 transition-all duration-200",
          fullscreen
            ? "!h-screen !w-screen !max-w-none !rounded-none"
            : "h-[min(700px,88vh)] max-w-4xl sm:max-w-4xl",
        )}
        data-ocid="grammar.dialog"
      >
        {open && (
          <GrammarBody
            onClose={() => setOpen("grammarOpen", false)}
            fullscreen={fullscreen}
            onToggleFullscreen={() => setFullscreen((f) => !f)}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
