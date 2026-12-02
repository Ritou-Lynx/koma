import { formatTime } from "@/lib/time";
import { cn } from "@/lib/utils";
import { SPEEDS, durationOf, useSession } from "@/store/useSession";
import {
  AudioLines,
  EyeOff,
  Pause,
  Play,
  Repeat1,
  SkipBack,
  SkipForward,
} from "lucide-react";
import { useRef, useState } from "react";
import { ToolButton } from "./ToolButton";

function Scrubber() {
  const t = useSession((s) => s.currentTime);
  const duration = useSession(durationOf);
  const cues = useSession((s) => s.data.cues);
  const seek = useSession((s) => s.seek);
  const ref = useRef<HTMLDivElement>(null);
  const [hoverInfo, setHoverInfo] = useState<{
    pct: number;
    sec: number;
  } | null>(null);

  const pct = duration > 0 ? Math.min(100, (t / duration) * 100) : 0;

  const updateHover = (clientX: number) => {
    const el = ref.current;
    if (!el || duration <= 0) {
      setHoverInfo(null);
      return;
    }
    const r = el.getBoundingClientRect();
    if (r.width <= 0) return;
    const ratio = Math.min(1, Math.max(0, (clientX - r.left) / r.width));
    setHoverInfo({ pct: ratio * 100, sec: ratio * duration });
  };

  const seekAt = (clientX: number) => {
    const el = ref.current;
    if (!el || duration <= 0) return;
    const r = el.getBoundingClientRect();
    seek(((clientX - r.left) / r.width) * duration);
  };

  return (
    <div
      ref={ref}
      role="slider"
      tabIndex={0}
      aria-label="播放进度"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(t)}
      aria-valuetext={formatTime(t)}
      data-ocid="transport.progress.input"
      className="group relative h-5 cursor-pointer touch-none focus-visible:outline-none"
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        updateHover(e.clientX);
        seekAt(e.clientX);
      }}
      onPointerMove={(e) => {
        updateHover(e.clientX);
        if (e.currentTarget.hasPointerCapture(e.pointerId)) seekAt(e.clientX);
      }}
      onPointerLeave={() => setHoverInfo(null)}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          e.stopPropagation();
          seek(t + (e.key === "ArrowLeft" ? -2 : 2));
        }
      }}
    >
      {hoverInfo && duration > 0 && (
        <>
          <span
            className="pointer-events-none absolute -top-6 z-20 -translate-x-1/2 rounded bg-popover px-1.5 py-0.5 font-mono text-[11px] tabular text-popover-foreground shadow-subtle ring-1 ring-border/70"
            style={{
              left: `${Math.min(96, Math.max(4, hoverInfo.pct))}%`,
            }}
          >
            {formatTime(hoverInfo.sec)}
          </span>
          <span
            className="pointer-events-none absolute top-1/2 h-3 w-px -translate-y-1/2 bg-foreground/50"
            style={{ left: `${hoverInfo.pct}%` }}
          />
        </>
      )}
      <div className="absolute inset-x-0 top-1/2 h-px -translate-y-1/2 bg-border transition-smooth group-hover:h-[3px]" />
      {duration > 0 &&
        cues.length <= 250 &&
        cues
          .filter((c) => c.start_ms / 1000 < duration)
          .map((c) => (
            <span
              key={c.index}
              className="absolute top-1/2 h-2 w-px -translate-y-1/2 bg-muted-foreground/45"
              style={{ left: `${(c.start_ms / 1000 / duration) * 100}%` }}
            />
          ))}
      <div
        className="absolute left-0 top-1/2 h-px -translate-y-1/2 bg-primary transition-smooth group-hover:h-[3px]"
        style={{ width: `${pct}%` }}
      />
      <span
        className="absolute top-1/2 h-3 w-0.5 -translate-y-1/2 rounded-full bg-primary group-focus-visible:ring-2 group-focus-visible:ring-ring"
        style={{ left: `calc(${pct}% - 1px)` }}
      />
    </div>
  );
}

export function Transport() {
  const playing = useSession((s) => s.playing);
  const t = useSession((s) => s.currentTime);
  const duration = useSession(durationOf);
  const rate = useSession((s) => s.rate);
  const loop = useSession((s) => s.loop);
  const blind = useSession((s) => s.blind);
  const furigana = useSession((s) => s.furigana);
  const showTranslation = useSession((s) => s.showTranslation);
  const autoPause = useSession((s) => s.autoPause);
  const language = useSession((s) => s.data.language);

  const togglePlay = useSession((s) => s.togglePlay);
  const stepCue = useSession((s) => s.stepCue);
  const toggle = useSession((s) => s.toggle);
  const setRate = useSession((s) => s.setRate);

  return (
    <div className="shrink-0 px-4 pb-2 pt-1.5 dark:bg-stage lg:px-5">
      <Scrubber />
      <div className="mt-1 flex flex-wrap items-center gap-0.5">
        <ToolButton
          label={playing ? "暂停" : "播放"}
          shortcut="Space"
          onClick={togglePlay}
          ocid="transport.play.toggle"
        >
          {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
        </ToolButton>
        <ToolButton
          label="上一句"
          shortcut="←"
          onClick={() => stepCue(-1)}
          ocid="transport.prev_line.button"
        >
          <SkipBack className="size-3.5" />
        </ToolButton>
        <ToolButton
          label="下一句"
          shortcut="→"
          onClick={() => stepCue(1)}
          ocid="transport.next_line.button"
        >
          <SkipForward className="size-3.5" />
        </ToolButton>
        <ToolButton
          label="单句循环"
          shortcut="R"
          pressed={loop}
          onClick={() => toggle("loop")}
          ocid="transport.loop.toggle"
          className={cn(loop && "text-primary hover:text-primary")}
        >
          <Repeat1 className="size-3.5" />
        </ToolButton>

        <span
          className="ml-1.5 font-mono text-xs tabular text-foreground"
          data-ocid="transport.time"
        >
          {formatTime(t)}
          <span className="text-muted-foreground"> / {formatTime(duration)}</span>
        </span>

        <div className="ml-auto flex items-center gap-0.5">
          <ToolButton
            label="盲听遮罩"
            shortcut="B"
            pressed={blind}
            onClick={() => toggle("blind")}
            ocid="transport.blind.toggle"
          >
            <EyeOff className="size-3.5" />
          </ToolButton>

          <ToolButton
            label="显示译文"
            shortcut="T"
            pressed={showTranslation}
            onClick={() => toggle("showTranslation")}
            ocid="transport.translation.toggle"
          >
            <span className="font-body text-[12px] font-medium leading-none">
              译
            </span>
          </ToolButton>

          {language === "ja" && (
            <ToolButton
              label="显示振假名"
              shortcut="F"
              pressed={furigana}
              onClick={() => toggle("furigana")}
              ocid="transport.furigana.toggle"
            >
              <span
                lang="ja"
                className="font-body text-[13px] font-medium leading-none"
              >
                あ
              </span>
            </ToolButton>
          )}

          <ToolButton
            label="句末停顿"
            shortcut="E"
            pressed={autoPause}
            onClick={() => toggle("autoPause")}
            ocid="transport.autopause.toggle"
            className={cn(autoPause && "text-primary hover:text-primary")}
          >
            <AudioLines className="size-3.5" />
            <span>句末停顿</span>
          </ToolButton>

          <span
            className="mx-1 hidden h-4 w-px bg-border dark:block"
            aria-hidden
          />

          <fieldset
            className="m-0 flex items-center rounded-md border-0 bg-muted p-0.5"
            aria-label="倍速"
          >
            {SPEEDS.map((v) => (
              <button
                key={v}
                type="button"
                aria-pressed={rate === v}
                data-ocid={`transport.speed_${String(v).replace(".", "_")}.radio`}
                onClick={() => setRate(v)}
                className={cn(
                  "h-6 rounded-[4px] px-1.5 font-mono text-[11px] tabular transition-smooth focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
                  rate === v
                    ? "bg-card text-foreground shadow-subtle dark:bg-secondary"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {v}×
              </button>
            ))}
          </fieldset>
        </div>
      </div>
    </div>
  );
}
