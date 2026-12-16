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
  Layers,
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
import { Fragment, type ReactNode, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { MarkdownText } from "./MarkdownText";

const LEVELS = ["ALL", "N5", "N4", "N3", "N2", "N1"] as const;
const MASTERY_OPTS: GrammarMastery[] = ["未学", "模糊", "掌握"];

const TABLE_SEP_RE = /^\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$/;
const INLINE_BOLD_CODE_RE = /(\*\*[^*\n]+\*\*|`[^`\n]+`)/g;
const QUOTED_GLOSS_RE = /(“[^”\n]+”|「[^」\n]+」)/g;

interface ParsedTable {
  headers: string[];
  rows: string[][];
}

interface ParsedExample {
  jp: string;
  zh: string;
  examTag?: string;
}

interface ParsedEntry {
  title: string;
  pageTag?: string;
  connect?: string;
  meaning?: string;
  examples: ParsedExample[];
  notes: string[];
}

interface ParsedGrammarSheet {
  tables: ParsedTable[];
  entries: ParsedEntry[];
  extraMarkdown: string;
}

function splitRowCells(line: string): string[] {
  let clean = line.trim();
  if (clean.startsWith("|")) clean = clean.slice(1);
  if (clean.endsWith("|")) clean = clean.slice(0, -1);
  return clean.split("|").map((c) => c.trim());
}

function stripBold(s: string): string {
  return s.replace(/\*\*([^*]+)\*\*/g, "$1").trim();
}

function parseExampleLine(raw: string): ParsedExample {
  let text = raw.trim().replace(/^△\s*/, "");
  let examTag: string | undefined;
  const examMatch = /【([^】]*真[題题][^】]*)】/.exec(text);
  if (examMatch) {
    examTag = examMatch[1].trim();
    text = text.replace(examMatch[0], "").trim();
  }
  const slashIdx = text.indexOf("/");
  if (slashIdx > 0) {
    const jp = text.slice(0, slashIdx).replace(/。。+/g, "。").trim();
    const zh = text.slice(slashIdx + 1).trim();
    return { jp, zh, examTag };
  }
  return { jp: text, zh: "", examTag };
}

function splitNumberedNotes(note: string): string[] {
  const parts = note
    .split(/(?=[①②③④⑤])/)
    .map((p) => p.trim())
    .filter(Boolean);
  return parts.length > 0 ? parts : [note.trim()];
}

function parseGrammarMarkdown(md: string): ParsedGrammarSheet {
  const lines = md.replace(/\r\n/g, "\n").split("\n");
  const tables: ParsedTable[] = [];
  const entries: ParsedEntry[] = [];
  const extraLines: string[] = [];

  let i = 0;
  let curEntry: ParsedEntry | null = null;

  const flushEntry = () => {
    if (curEntry) {
      entries.push(curEntry);
      curEntry = null;
    }
  };

  while (i < lines.length) {
    const trimmed = lines[i].trim();
    if (!trimmed) {
      i += 1;
      continue;
    }

    // Parse GFM table
    if (
      !curEntry &&
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      TABLE_SEP_RE.test(lines[i + 1].trim())
    ) {
      const headers = splitRowCells(trimmed);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().includes("|")) {
        rows.push(splitRowCells(lines[i]));
        i += 1;
      }
      tables.push({ headers, rows });
      continue;
    }

    // Parse #### Entry Header
    const h4 = /^#{3,4}\s+(.+)$/.exec(trimmed);
    if (h4) {
      flushEntry();
      let rawTitle = stripBold(h4[1]);
      let pageTag: string | undefined;
      const pgMatch = /[（(](P\.\s*\d+)[）)]\s*$/i.exec(rawTitle);
      if (pgMatch) {
        pageTag = pgMatch[1].replace(/\s+/g, "");
        rawTitle = rawTitle.slice(0, pgMatch.index).trim();
      }
      curEntry = {
        title: rawTitle,
        pageTag,
        examples: [],
        notes: [],
      };
      i += 1;
      continue;
    }

    if (curEntry && /^[-*•]\s+/.test(trimmed)) {
      const body = trimmed.replace(/^[-*•]\s+/, "").trim();
      const connMatch = /^\*\*接续\*\*\s*[：:]\s*(.+)$/.exec(body);
      const descMatch = /^\*\*说明\*\*\s*[：:]\s*(.+)$/.exec(body);
      const noteMatch = /^\*\*注意\*\*\s*[：:]\s*(.+)$/.exec(body);

      if (connMatch) {
        curEntry.connect = curEntry.connect
          ? `${curEntry.connect} ； ${connMatch[1].trim()}`
          : connMatch[1].trim();
      } else if (descMatch) {
        curEntry.meaning = curEntry.meaning
          ? `${curEntry.meaning} ${descMatch[1].trim()}`
          : descMatch[1].trim();
      } else if (noteMatch) {
        curEntry.notes.push(...splitNumberedNotes(noteMatch[1]));
      } else {
        curEntry.examples.push(parseExampleLine(body));
      }
      i += 1;
      continue;
    }

    if (curEntry) {
      curEntry.meaning = curEntry.meaning
        ? `${curEntry.meaning} ${trimmed}`
        : trimmed;
    } else if (!/^(?:---|\*\*\*|___)$/.test(trimmed)) {
      extraLines.push(lines[i]);
    }
    i += 1;
  }

  flushEntry();
  return {
    tables,
    entries,
    extraMarkdown: extraLines.join("\n").trim(),
  };
}

function renderRichCell(text: string): ReactNode[] {
  const parts = text.split(INLINE_BOLD_CODE_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-foreground">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code
          key={idx}
          className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[0.9em] text-foreground"
        >
          {part.slice(1, -1)}
        </code>
      );
    }
    return <Fragment key={idx}>{part}</Fragment>;
  });
}

function renderHighlightedProse(text: string): ReactNode[] {
  const parts = text.split(QUOTED_GLOSS_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith("“") && part.endsWith("”")) {
      return (
        <span key={idx} className="font-medium text-primary">
          {part}
        </span>
      );
    }
    if (part.startsWith("「") && part.endsWith("」")) {
      return (
        <span
          key={idx}
          lang="ja"
          className="rounded bg-secondary/75 px-1 py-0.5 font-display text-[0.96em] font-medium text-foreground"
        >
          {part}
        </span>
      );
    }
    return <Fragment key={idx}>{part}</Fragment>;
  });
}

function GrammarEntryCard({
  entry,
  rate,
}: {
  entry: ParsedEntry;
  rate: number;
}) {
  const connectSegments = entry.connect
    ? entry.connect
        .split(/\s*[；;/]\s*/)
        .map((s) => s.trim())
        .filter(Boolean)
    : [];

  return (
    <article className="space-y-4 rounded-xl border border-border/75 bg-secondary/[0.16] p-5 sm:p-6">
      {/* Entry header */}
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-border/50 pb-3">
        <h3
          lang="ja"
          className="font-display text-lg font-semibold tracking-wide text-foreground sm:text-[19px]"
        >
          {entry.title}
        </h3>
        {entry.pageTag && (
          <span className="rounded-md bg-secondary/80 px-2 py-0.5 font-mono text-xs text-muted-foreground">
            {entry.pageTag}
          </span>
        )}
      </div>

      {/* Formula bar for 接续 */}
      {connectSegments.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg bg-secondary/55 px-3.5 py-2.5">
          <span className="shrink-0 rounded bg-background/90 px-2 py-0.5 text-xs font-medium text-muted-foreground shadow-2xs">
            接续
          </span>
          <div className="flex flex-wrap items-center gap-1.5 text-[14.5px] leading-relaxed text-foreground">
            {connectSegments.map((seg, idx) => (
              <Fragment key={idx}>
                {idx > 0 && (
                  <span className="px-0.5 text-muted-foreground/60">·</span>
                )}
                <span
                  lang="ja"
                  className="rounded-md bg-background/70 px-2.5 py-0.5 font-medium"
                >
                  {seg}
                </span>
              </Fragment>
            ))}
          </div>
        </div>
      )}

      {/* Core explanation */}
      {entry.meaning && (
        <p className="text-[15.5px] leading-[1.85] text-foreground/95">
          {renderHighlightedProse(entry.meaning)}
        </p>
      )}

      {/* Bilingual stacked examples with one-click TTS */}
      {entry.examples.length > 0 && (
        <div className="divide-y divide-border/55 rounded-lg border border-border/65 bg-background/85">
          {entry.examples.map((ex, idx) => (
            <div
              key={idx}
              className="flex items-start justify-between gap-3 px-4 py-3.5"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-baseline gap-2">
                  <p
                    lang="ja"
                    className="font-display text-[16px] leading-[1.75] text-foreground"
                  >
                    {ex.jp}
                  </p>
                  {ex.examTag && (
                    <span className="rounded bg-secondary px-1.5 py-0.5 text-[11px] text-muted-foreground">
                      {ex.examTag}
                    </span>
                  )}
                </div>
                {ex.zh && (
                  <p className="text-[14px] leading-relaxed text-muted-foreground">
                    {ex.zh}
                  </p>
                )}
              </div>

              <button
                type="button"
                aria-label="朗读例句"
                title="朗读例句"
                onClick={() => void speak(ex.jp, "ja", rate)}
                className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
              >
                <Volume2 className="size-4" />
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Subtle callout for 注意 / exceptions */}
      {entry.notes.length > 0 && (
        <div className="space-y-1.5 rounded-lg bg-primary/[0.06] px-4 py-3 text-[14px] leading-[1.8] text-foreground/90">
          {entry.notes.map((nt, idx) => (
            <p key={idx}>{renderHighlightedProse(nt)}</p>
          ))}
        </div>
      )}
    </article>
  );
}

function GrammarSheetView({
  markdown,
  clusterKey,
  rate,
}: {
  markdown: string;
  clusterKey: string;
  rate: number;
}) {
  const sheet = useMemo(() => parseGrammarMarkdown(markdown), [markdown]);
  const [selectedEntryIdx, setSelectedEntryIdx] = useState(0);
  const [expandAll, setExpandAll] = useState(false);

  useEffect(() => {
    setSelectedEntryIdx(0);
    setExpandAll(false);
  }, [clusterKey]);

  const hasEntries = sheet.entries.length > 0;
  const safeIdx = Math.min(
    selectedEntryIdx,
    Math.max(0, sheet.entries.length - 1),
  );

  return (
    <div className="space-y-6">
      {/* Spacious overview comparison tables */}
      {sheet.tables.map((tbl, ti) => {
        // Drop redundant 4th "例句" column in overview table when detailed entry cards exist below
        const trimExampleCol =
          hasEntries &&
          tbl.headers.length === 4 &&
          tbl.headers[3].includes("例");
        const visibleHeaders = trimExampleCol
          ? tbl.headers.slice(0, 3)
          : tbl.headers;
        const canSelectRow =
          ti === 0 && hasEntries && tbl.rows.length === sheet.entries.length;

        return (
          <div
            key={ti}
            className="overflow-x-auto rounded-xl border border-border/80 bg-background/75 shadow-2xs"
          >
            <table className="w-full border-collapse text-left text-[14.5px] leading-relaxed">
              <thead>
                <tr className="border-b border-border bg-secondary/45 text-[13px] text-muted-foreground">
                  {visibleHeaders.map((h, hi) => (
                    <th
                      key={hi}
                      className="whitespace-nowrap px-4 py-3 font-medium"
                    >
                      {stripBold(h)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {tbl.rows.map((row, ri) => {
                  const isFocusedRow =
                    canSelectRow && !expandAll && ri === safeIdx;
                  return (
                    <tr
                      key={ri}
                      onClick={
                        canSelectRow
                          ? () => {
                              setSelectedEntryIdx(ri);
                              setExpandAll(false);
                            }
                          : undefined
                      }
                      className={cn(
                        "transition-smooth",
                        canSelectRow && "cursor-pointer",
                        isFocusedRow
                          ? "bg-primary/[0.06]"
                          : "hover:bg-secondary/35",
                      )}
                    >
                      {visibleHeaders.map((_, ci) => {
                        const cellVal = row[ci] ?? "";
                        return (
                          <td
                            key={ci}
                            lang={ci <= 1 ? "ja" : undefined}
                            className={cn(
                              "px-4 py-3.5 align-top",
                              ci === 0
                                ? "font-display text-[15px] font-medium text-foreground sm:whitespace-nowrap"
                                : "text-foreground/90",
                            )}
                          >
                            {renderRichCell(cellVal)}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        );
      })}

      {/* Entry selector bar + structured visual cards */}
      {hasEntries && (
        <div className="space-y-4">
          {sheet.entries.length > 1 && (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                {sheet.entries.map((ent, idx) => {
                  const active = !expandAll && idx === safeIdx;
                  const shortLabel =
                    ent.title.length > 18
                      ? `${ent.title.slice(0, 17)}…`
                      : ent.title;
                  return (
                    <button
                      key={idx}
                      type="button"
                      title={ent.title}
                      onClick={() => {
                        setSelectedEntryIdx(idx);
                        setExpandAll(false);
                      }}
                      className={cn(
                        "rounded-lg px-3 py-1.5 font-display text-[13.5px] transition-smooth",
                        active
                          ? "bg-foreground text-background font-medium shadow-2xs"
                          : "bg-secondary/65 text-muted-foreground hover:bg-secondary hover:text-foreground",
                      )}
                    >
                      {shortLabel}
                    </button>
                  );
                })}
              </div>

              <button
                type="button"
                onClick={() => setExpandAll((v) => !v)}
                className={cn(
                  "inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-2.5 text-xs transition-smooth",
                  expandAll
                    ? "bg-primary/12 text-primary font-medium"
                    : "text-muted-foreground hover:bg-secondary hover:text-foreground",
                )}
              >
                <Layers className="size-3.5" />
                <span>{expandAll ? "单条精读" : `展开全部 (${sheet.entries.length})`}</span>
              </button>
            </div>
          )}

          {expandAll ? (
            <div className="space-y-4">
              {sheet.entries.map((ent, idx) => (
                <GrammarEntryCard key={idx} entry={ent} rate={rate} />
              ))}
            </div>
          ) : (
            sheet.entries[safeIdx] && (
              <GrammarEntryCard entry={sheet.entries[safeIdx]} rate={rate} />
            )
          )}
        </div>
      )}

      {sheet.extraMarkdown && (
        <MarkdownText
          text={sheet.extraMarkdown}
          className="space-y-3 text-[15px]"
        />
      )}
    </div>
  );
}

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
      {/* Clean top bar */}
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

          <div className="inline-flex rounded-md bg-secondary/70 p-0.5 text-[13px]">
            {LEVELS.map((lv) => (
              <button
                key={lv}
                type="button"
                onClick={() => setLevel(lv)}
                className={cn(
                  "rounded px-2.5 py-1 transition-smooth",
                  level === lv
                    ? "bg-background text-foreground font-medium shadow-xs"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {lv === "ALL" ? "全部" : lv}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          <div className="relative mr-1 w-44 sm:w-56">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索语法点…"
              className="h-8 w-full rounded-md border bg-background pl-8 pr-2.5 text-[13px] text-foreground placeholder:text-muted-foreground/55 focus:border-ring/70 focus:outline-none"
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

      {/* Two-pane body */}
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
        {/* Left sidebar: natural multi-line wrap, no redundant hover tooltips */}
        {sidebarOpen && (
          <aside className="w-full shrink-0 overflow-y-auto scrollbar-thin seam-b p-2.5 md:w-72 md:border-r md:border-border/60 md:border-b-0 lg:w-80">
            {listLoading ? (
              <div className="flex items-center justify-center py-8 text-muted-foreground">
                <Loader2 className="size-4 animate-spin" />
              </div>
            ) : clusters.length === 0 ? (
              <p className="px-3 py-6 text-center text-sm text-muted-foreground">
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
                      "mb-1 flex w-full items-start justify-between gap-2.5 rounded-lg px-3 py-2.5 text-left text-[13.5px] leading-snug transition-smooth",
                      active
                        ? "bg-secondary text-foreground font-medium"
                        : "text-muted-foreground hover:bg-secondary/50 hover:text-foreground",
                    )}
                  >
                    <span lang="ja" className="min-w-0 flex-1 break-words">
                      {item.title}
                    </span>
                    <span className="mt-0.5 flex shrink-0 items-center gap-1.5">
                      {hasMark && (
                        <span className="size-1.5 rounded-full bg-primary" />
                      )}
                      <span className="font-mono text-[11px] opacity-75">
                        {item.level}
                      </span>
                    </span>
                  </button>
                );
              })
            )}
          </aside>
        )}

        {/* Main reading & practice sheet */}
        <main className="min-h-0 min-w-0 flex-1 overflow-y-auto scrollbar-thin px-6 py-7 sm:px-9">
          {detailLoading || !detail ? (
            <div className="flex h-40 items-center justify-center text-muted-foreground">
              {detailLoading && <Loader2 className="size-4 animate-spin" />}
            </div>
          ) : (
            <div
              className={cn(
                "mx-auto space-y-8 pb-8",
                fullscreen ? "max-w-6xl" : "max-w-4xl",
              )}
            >
              {/* Cluster title + mastery controls */}
              <div className="flex flex-wrap items-start justify-between gap-4">
                <h2
                  lang="ja"
                  className="font-display text-2xl leading-snug font-medium text-foreground"
                >
                  {detail.title}
                </h2>

                <div className="flex shrink-0 items-center gap-2">
                  <div className="inline-flex rounded-lg bg-secondary/70 p-0.5 text-[13px]">
                    {MASTERY_OPTS.map((m) => (
                      <button
                        key={m}
                        type="button"
                        disabled={savingProg}
                        onClick={() => void handleMasteryChange(m)}
                        className={cn(
                          "rounded-md px-3 py-1 transition-smooth",
                          detail.mastery === m
                            ? "bg-background text-foreground font-medium shadow-xs"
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
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-secondary px-3 text-[13px] text-foreground transition-smooth hover:bg-muted"
                  >
                    <Target className="size-3.5 text-primary" />
                    <span>今日重点</span>
                  </button>
                </div>
              </div>

              {/* Structured visual grammar sheet */}
              <GrammarSheetView
                markdown={detail.markdown_body}
                clusterKey={detail.cluster_id}
                rate={rate}
              />

              {/* Weak points + on-demand quiz trigger */}
              {detail.sub_items.length > 0 && (
                <section className="space-y-3.5 seam-t pt-6">
                  <div className="flex items-center justify-between">
                    <h3 className="text-[13px] font-medium text-muted-foreground">
                      易混点
                    </h3>
                    <button
                      type="button"
                      disabled={practicing}
                      onClick={() => void handleGeneratePractice()}
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-primary px-3.5 text-[13px] font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-50"
                    >
                      {practicing ? (
                        <Loader2 className="size-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="size-3.5" />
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

                  <div className="space-y-1.5">
                    {detail.sub_items.map((sub) => {
                      const checked = detail.weak_sub_items.includes(sub.id);
                      return (
                        <label
                          key={sub.id}
                          className={cn(
                            "flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-[14.5px] transition-smooth",
                            checked
                              ? "bg-primary/8 text-foreground font-medium"
                              : "text-foreground/85 hover:bg-secondary/45",
                          )}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => void toggleWeakSubItem(sub.id)}
                            className="size-4 accent-primary"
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
                    className="mt-1 h-9 w-full rounded-lg border bg-background px-3.5 text-[14px] text-foreground placeholder:text-muted-foreground/50 focus:border-ring/70 focus:outline-none"
                  />
                </section>
              )}

              {/* Practice items */}
              {practiceItems.length > 0 && (
                <section className="space-y-5 seam-t pt-6">
                  {practiceItems.map((item, idx) => {
                    const picked = pickedOption[idx];
                    const revealed = Boolean(revealedAnswer[idx]);
                    return (
                      <div key={idx} className="space-y-3 text-sm">
                        <p className="text-[15px] font-medium leading-relaxed text-foreground">
                          {idx + 1}. {item.question}
                        </p>

                        {item.options.length > 0 && (
                          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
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
                                    "rounded-lg border px-3.5 py-2.5 text-left text-[14px] transition-smooth",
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
                            className="text-[13px] text-muted-foreground hover:text-foreground"
                          >
                            看答案
                          </button>
                        ) : (
                          <p className="rounded-lg bg-secondary/45 px-4 py-3 text-[14px] leading-relaxed text-muted-foreground">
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

              {/* Corpus matches from local episodes */}
              {detail.corpus_matches.length > 0 && (
                <section className="space-y-3 seam-t pt-6">
                  <h3 className="text-[13px] font-medium text-muted-foreground">
                    剧集例句
                  </h3>
                  <div className="divide-y divide-border/55 rounded-xl border border-border/65 bg-background/70 px-4">
                    {detail.corpus_matches.map((m, mi) => (
                      <div
                        key={`${m.session_id}-${m.cue_index}-${mi}`}
                        className="flex items-center justify-between gap-3 py-3.5"
                      >
                        <div className="min-w-0 flex-1">
                          <p
                            lang="ja"
                            className="font-display text-[15.5px] leading-relaxed text-foreground"
                          >
                            {m.text}
                          </p>
                          <p className="mt-0.5 truncate text-[13px] text-muted-foreground">
                            {m.episode_title} · {formatMs(m.start_ms)}
                            {m.translation ? ` · ${m.translation}` : ""}
                          </p>
                        </div>

                        <div className="flex shrink-0 items-center gap-1">
                          <button
                            type="button"
                            aria-label="朗读"
                            title="朗读"
                            onClick={() => void speak(m.text, "ja", rate)}
                            className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-foreground"
                          >
                            <Volume2 className="size-4" />
                          </button>
                          <button
                            type="button"
                            aria-label="跳转原剧"
                            title="跳转原剧"
                            onClick={() => void handleJumpToEpisode(m)}
                            className="flex size-8 items-center justify-center rounded-md text-muted-foreground hover:bg-secondary hover:text-primary"
                          >
                            <Play className="size-4" />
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
            ? "safe-top-pad !h-dvh !w-screen !max-w-none !rounded-none"
            : "h-[min(820px,86dvh)] max-w-6xl sm:max-w-6xl",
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
