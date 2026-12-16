import { echoApi } from "@/lib/api";
import { speak } from "@/lib/speech";
import { cueIndexAt } from "@/lib/time";
import { cn } from "@/lib/utils";
import { getThreadForCue, sessionKeyOf, useSession } from "@/store/useSession";
import type { Cue } from "@/types/echo";
import {
  Check,
  ExternalLink,
  Languages,
  Mic,
  MessageCircle,
  Sparkles,
  Volume2,
} from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { TokenText } from "./TokenText";

interface ParagraphGroup {
  key: string;
  isHeading: boolean;
  cues: Cue[];
}

function groupCuesIntoParagraphs(cues: Cue[]): ParagraphGroup[] {
  const groups: ParagraphGroup[] = [];
  for (const cue of cues) {
    const spk = (cue.speaker || "").trim();
    const isHeading = spk.startsWith("H:");
    if (isHeading) {
      groups.push({
        key: `h-${cue.index}`,
        isHeading: true,
        cues: [cue],
      });
      continue;
    }
    const groupKey = spk || `auto-${Math.floor(cue.index / 3)}`;
    const prev = groups[groups.length - 1];
    if (prev && !prev.isHeading && prev.key === groupKey) {
      prev.cues.push(cue);
    } else {
      groups.push({
        key: groupKey,
        isHeading: false,
        cues: [cue],
      });
    }
  }
  return groups;
}

export function ArticleStage() {
  const sessionId = useSession((s) => s.sessionId);
  const title = useSession((s) => s.title);
  const episode = useSession((s) => s.episode);
  const data = useSession((s) => s.data);
  const currentTime = useSession((s) => s.currentTime);
  const rate = useSession((s) => s.rate);
  const furigana = useSession((s) => s.furigana);
  const showTranslation = useSession((s) => s.showTranslation);
  const enriching = useSession((s) => s.enriching);
  const enriched = useSession((s) => s.enriched);
  const threads = useSession((s) => s.threads);

  const toggle = useSession((s) => s.toggle);
  const gotoCue = useSession((s) => s.gotoCue);
  const prefillAskInput = useSession((s) => s.prefillAskInput);
  const enrichCurrentSession = useSession((s) => s.enrichCurrentSession);

  const [copiedVoiceCtx, setCopiedVoiceCtx] = useState(false);

  const cues = data.cues;
  const activeIdx = Math.max(0, cueIndexAt(cues, currentTime));
  const sKey = sessionKeyOf({ sessionId, title });
  const paragraphs = useMemo(() => groupCuesIntoParagraphs(cues), [cues]);
  const sourceUrl = data.source_subtitle?.startsWith("http")
    ? data.source_subtitle
    : "";

  const handleCopyVoiceCompanion = async () => {
    try {
      const ctx = await echoApi.getActiveStudyContext();
      await navigator.clipboard.writeText(ctx.sesame_guide_prompt);
      setCopiedVoiceCtx(true);
      toast.success("已复制当前文章共读上下文（可直接发给语音助手或通过 MCP 读取）");
      window.setTimeout(() => setCopiedVoiceCtx(false), 1800);
    } catch {
      const fallback = `我正在精读《${title}》，请结合下文用语音和我边读边聊，不要整段剧透翻译，等我提问或抽问我关键表达：\n\n${cues
        .map((c) => c.text)
        .join(" ")
        .slice(0, 2400)}`;
      try {
        await navigator.clipboard.writeText(fallback);
        toast.success("已复制文章共读提示词");
      } catch {
        toast.error("复制失败");
      }
    }
  };

  return (
    <div
      className="flex h-full min-h-0 flex-col bg-card"
      data-ocid="article.stage"
    >
      {/* Editorial toolbar: clean, fixed, non-scrolling */}
      <header className="flex h-10 shrink-0 items-center justify-between gap-2 seam-b px-5">
        <div className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
          <span className="font-mono text-[11px] text-muted-foreground">
            {data.language.toUpperCase()}
          </span>
          {sourceUrl && (
            <a
              href={sourceUrl}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
            >
              <span>原文</span>
              <ExternalLink className="size-3" />
            </a>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {data.language === "ja" && (
            <button
              type="button"
              onClick={() => toggle("furigana")}
              className={cn(
                "h-7 rounded-md px-2 text-xs transition-smooth",
                furigana
                  ? "bg-primary/10 text-primary"
                  : "text-muted-foreground hover:bg-secondary hover:text-foreground",
              )}
            >
              注音
            </button>
          )}

          <button
            type="button"
            onClick={() => toggle("showTranslation")}
            className={cn(
              "inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs transition-smooth",
              showTranslation
                ? "bg-primary/10 text-primary"
                : "text-muted-foreground hover:bg-secondary hover:text-foreground",
            )}
          >
            <Languages className="size-3.5" />
            <span>译文</span>
          </button>

          {!enriched && cues.length > 0 && (
            <button
              type="button"
              disabled={enriching}
              onClick={() => void enrichCurrentSession()}
              className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground disabled:opacity-50"
            >
              <Sparkles className="size-3.5 text-primary" />
              <span>{enriching ? "处理中…" : "校准短语"}</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => void handleCopyVoiceCompanion()}
            className="inline-flex h-7 items-center gap-1 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted"
          >
            {copiedVoiceCtx ? (
              <Check className="size-3.5 text-primary" />
            ) : (
              <Mic className="size-3.5 text-primary" />
            )}
            <span>语音伴读</span>
          </button>
        </div>
      </header>

      {/* Main non-linear reading sheet */}
      <div className="min-h-0 flex-1 overflow-y-auto scrollbar-thin px-7 py-7 lg:px-12 lg:py-9">
        <article
          data-selection-zone="subtitle"
          className="mx-auto max-w-2xl space-y-6"
        >
          <h1
            lang={data.language}
            className="border-b border-border/60 pb-4 font-display text-2xl leading-snug font-medium text-foreground lg:text-[26px]"
          >
            {title}
          </h1>

          <div className="space-y-5">
            {paragraphs.map((group) => {
              if (group.isHeading) {
                const hCue = group.cues[0];
                return (
                  <h2
                    key={group.key}
                    lang={data.language}
                    className="pt-3 font-display text-lg font-medium text-foreground"
                  >
                    <TokenText
                      cue={hCue}
                      language={data.language}
                      interactive
                      showRuby={furigana && data.language === "ja"}
                    />
                  </h2>
                );
              }

              const paraTranslations = group.cues
                .map((c) => c.translation.trim())
                .filter(Boolean);

              return (
                <div key={group.key} className="space-y-1.5">
                  <p
                    lang={data.language}
                    className={cn(
                      "font-display text-[17px] leading-[1.95] text-foreground/95",
                      data.language === "en" && "tracking-[0.01em]",
                    )}
                  >
                    {group.cues.map((cue, idx) => {
                      const isFocused = cue.index === activeIdx;
                      const hasThread =
                        getThreadForCue(threads, sKey, cue).length > 0;
                      return (
                        <span
                          key={cue.index}
                          onMouseDown={() => {
                            if (cue.index !== activeIdx) {
                              useSession.setState({
                                currentTime: cue.start_ms / 1000,
                              });
                            }
                          }}
                          onClick={() => {
                            if (cue.index !== activeIdx) {
                              gotoCue(cue.index);
                            }
                          }}
                          className={cn(
                            "group/sent inline rounded-xs transition-colors",
                            isFocused && "bg-primary/[0.06]",
                            idx > 0 && (data.language === "en" ? " ml-1.5" : ""),
                          )}
                        >
                          <TokenText
                            cue={cue}
                            language={data.language}
                            interactive
                            showRuby={furigana && data.language === "ja"}
                          />
                          <span className="ml-1 inline-flex translate-y-[2px] items-center gap-0.5 opacity-0 transition-opacity group-hover/sent:opacity-100">
                            <button
                              type="button"
                              aria-label="朗读此句"
                              title="朗读此句"
                              onClick={(e) => {
                                e.stopPropagation();
                                gotoCue(cue.index);
                                void speak(cue.text, data.language, rate);
                              }}
                              className="inline-flex size-5 items-center justify-center rounded text-muted-foreground hover:bg-secondary hover:text-foreground"
                            >
                              <Volume2 className="size-3" />
                            </button>
                            <button
                              type="button"
                              aria-label="针对此句追问 AI"
                              title="针对此句向右侧提问"
                              onClick={(e) => {
                                e.stopPropagation();
                                gotoCue(cue.index);
                                prefillAskInput(null);
                              }}
                              className="inline-flex size-5 items-center justify-center rounded text-muted-foreground hover:bg-secondary hover:text-primary"
                            >
                              <MessageCircle className="size-3" />
                            </button>
                          </span>
                          {hasThread && (
                            <button
                              type="button"
                              title="查看本句追问记录"
                              onClick={(e) => {
                                e.stopPropagation();
                                gotoCue(cue.index);
                                prefillAskInput(null);
                              }}
                              className="ml-0.5 inline-flex translate-y-[2px] text-primary/80"
                            >
                              <MessageCircle className="size-3" />
                            </button>
                          )}
                        </span>
                      );
                    })}
                  </p>

                  {showTranslation && paraTranslations.length > 0 && (
                    <p className="border-l-2 border-border/70 pl-3 text-xs leading-relaxed text-muted-foreground">
                      {paraTranslations.join(" ")}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </article>
      </div>
    </div>
  );
}
