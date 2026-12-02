import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cueIndexAt, formatMs } from "@/lib/time";
import { cn } from "@/lib/utils";
import { getThreadForCue, sessionKeyOf, useSession } from "@/store/useSession";
import { LocateFixed, MessageCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { TokenText } from "./TokenText";

export function Transcript() {
  const sessionId = useSession((s) => s.sessionId);
  const title = useSession((s) => s.title);
  const threads = useSession((s) => s.threads);
  const data = useSession((s) => s.data);
  const currentTime = useSession((s) => s.currentTime);
  const blind = useSession((s) => s.blind);
  const showTranslation = useSession((s) => s.showTranslation);
  const aiOpen = useSession((s) => s.aiOpen);
  const setOpen = useSession((s) => s.setOpen);
  const gotoCue = useSession((s) => s.gotoCue);

  const sKey = sessionKeyOf({ sessionId, title });

  const listRef = useRef<HTMLOListElement>(null);
  const programmaticUntilRef = useRef(0);
  const [awayFromActive, setAwayFromActive] = useState(false);

  const cues = data.cues;
  const activeIdx = cueIndexAt(cues, currentTime);
  const safeIdx = Math.max(0, activeIdx);

  const scrollToActive = useCallback(
    (behavior: ScrollBehavior = "smooth") => {
      const box = listRef.current;
      if (!box || cues.length === 0) return;
      const idx = Math.max(0, activeIdx);
      const row = box.querySelector<HTMLElement>(`[data-row="${idx}"]`);
      if (!row) return;
      programmaticUntilRef.current = performance.now() + 550;
      const target =
        row.offsetTop - box.clientHeight / 2 + row.clientHeight / 2;
      box.scrollTo({ top: Math.max(0, target), behavior });
      setAwayFromActive(false);
    },
    [activeIdx, cues.length],
  );

  // Auto-follow active cue unless user manually scrolled away to read other lines
  useEffect(() => {
    if (activeIdx < 0 || awayFromActive) return;
    scrollToActive("smooth");
  }, [activeIdx, awayFromActive, scrollToActive]);

  // Reset detached state when switching episodes
  useEffect(() => {
    setAwayFromActive(false);
  }, [data.subtitle_sha256, data.source_video]);

  const handleListScroll = () => {
    if (performance.now() < programmaticUntilRef.current) return;
    const box = listRef.current;
    if (!box || cues.length === 0) return;
    const row = box.querySelector<HTMLElement>(`[data-row="${safeIdx}"]`);
    if (!row) return;
    const viewTop = box.scrollTop;
    const viewBottom = viewTop + box.clientHeight;
    const rowTop = row.offsetTop;
    const rowBottom = rowTop + row.clientHeight;
    const isVisible = rowBottom > viewTop + 24 && rowTop < viewBottom - 24;
    setAwayFromActive(!isVisible);
  };

  return (
    <section
      className="flex h-full min-h-0 flex-col bg-card"
      aria-label="台词"
      data-ocid="transcript.panel"
    >
      <header className="flex h-10 shrink-0 items-center justify-between seam-b pl-5 pr-3">
        <h2 className="text-xs tracking-widest text-muted-foreground">台词</h2>
        <div className="flex items-center gap-1">
          {cues.length > 0 && (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label="定位到当前句"
                  data-ocid="transcript.locate.button"
                  onClick={() => scrollToActive("smooth")}
                  className={cn(
                    "inline-flex h-7 items-center gap-1.5 rounded-md px-2 font-mono text-[11px] tabular transition-smooth hover:bg-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                    awayFromActive
                      ? "bg-primary/10 text-primary"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <LocateFixed className="size-3.5 shrink-0" />
                  <span>{`${safeIdx + 1} / ${cues.length}`}</span>
                </button>
              </TooltipTrigger>
              <TooltipContent side="bottom" className="text-xs">
                定位到当前句
              </TooltipContent>
            </Tooltip>
          )}

          {cues.length === 0 && (
            <span className="px-2 font-mono text-[11px] tabular text-muted-foreground">
              0 / 0
            </span>
          )}

          {!aiOpen && (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label="展开提问面板"
                  data-ocid="ai.expand.button"
                  onClick={() => setOpen("aiOpen", true)}
                  className="flex size-7 items-center justify-center rounded-md text-primary transition-smooth hover:bg-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring active:scale-95"
                >
                  <MessageCircle className="size-4" />
                </button>
              </TooltipTrigger>
              <TooltipContent side="bottom">
                <kbd className="font-mono text-[10px]">/</kbd>
              </TooltipContent>
            </Tooltip>
          )}
        </div>
      </header>

      <ol
        ref={listRef}
        onScroll={handleListScroll}
        className="relative min-h-0 flex-1 overflow-y-auto scrollbar-thin py-1"
        data-ocid="transcript.list"
      >
        {cues.map((cue, i) => {
          const active = i === activeIdx;
          const hasDiscussion = getThreadForCue(threads, sKey, cue).length > 0;
          return (
            <li key={`${cue.index}-${i}`} data-row={i}>
              <button
                type="button"
                data-ocid={`transcript.item.${i + 1}`}
                aria-current={active ? "true" : undefined}
                onClick={() => {
                  setAwayFromActive(false);
                  gotoCue(i);
                }}
                className={cn(
                  "group flex w-full gap-3.5 border-l-2 px-5 py-2.5 text-left transition-smooth focus-visible:bg-secondary/50 focus-visible:outline-none",
                  active
                    ? "border-primary bg-primary/5 text-foreground"
                    : "border-transparent text-muted-foreground hover:bg-secondary/40 hover:text-foreground",
                )}
              >
                <span
                  className={cn(
                    "shrink-0 pt-[3px] font-mono text-[11px] tabular",
                    active ? "text-primary" : "text-muted-foreground/70",
                  )}
                >
                  {formatMs(cue.start_ms)}
                </span>
                <span className={cn("min-w-0 flex-1", blind && "veil")}>
                  <span
                    lang={data.language}
                    className="block font-display text-[15px] leading-relaxed"
                  >
                    <TokenText cue={cue} language={data.language} />
                  </span>
                  {active && showTranslation && cue.translation && (
                    <span className="mt-0.5 block text-xs leading-relaxed text-muted-foreground">
                      {cue.translation}
                    </span>
                  )}
                </span>
                {hasDiscussion && (
                  <span
                    title="本句有历史提问记录"
                    data-ocid={`transcript.thread_badge.${i + 1}`}
                    className="shrink-0 pt-[4px]"
                  >
                    <MessageCircle className="size-3 text-primary/80 shrink-0" />
                  </span>
                )}
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
