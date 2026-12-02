import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { LANG_LABEL, formatDuration, formatSize } from "@/lib/source";
import { cn } from "@/lib/utils";
import type { MediaLibraryItem, SessionSummary } from "@/types/echo";
import { ChevronRight, CircleCheck, Loader2, Trash2, X } from "lucide-react";
import { type ReactNode, useState } from "react";

export function splitLibraryName(name: string): {
  series: string;
  file: string;
} {
  const parts = name.split(" / ");
  if (parts.length <= 1) {
    return { series: "未分组片源", file: name };
  }
  return {
    series: parts[0].trim(),
    file: parts.slice(1).join(" / ").trim(),
  };
}

function Row({
  title,
  sub,
  cached,
  active,
  busy,
  onClick,
  ocid,
}: {
  title: ReactNode;
  sub: string;
  cached: boolean;
  active: boolean;
  busy?: boolean;
  onClick: () => void;
  ocid: string;
}) {
  return (
    <li>
      <button
        type="button"
        disabled={busy}
        onClick={onClick}
        aria-current={active || undefined}
        data-ocid={ocid}
        className={cn(
          "source-row flex w-full items-center gap-3 px-3 py-2.5 text-left disabled:opacity-60",
          active && "source-row-active",
        )}
      >
        <span className="min-w-0 flex-1">
          <span
            className={cn(
              "block truncate text-sm font-medium",
              active ? "text-primary" : "text-foreground",
            )}
          >
            {title}
          </span>
          <span className="mt-0.5 block truncate text-xs text-muted-foreground tabular">
            {sub}
          </span>
        </span>
        {busy && (
          <Loader2
            className="size-3.5 shrink-0 animate-spin text-primary"
            aria-hidden
          />
        )}
        {cached && (
          <Tooltip>
            <TooltipTrigger asChild>
              <span
                className="inline-flex shrink-0 items-center text-primary/75"
                aria-label="已缓存"
              >
                <CircleCheck className="size-4" />
              </span>
            </TooltipTrigger>
            <TooltipContent side="left">已缓存</TooltipContent>
          </Tooltip>
        )}
        {active && (
          <span className="flex shrink-0 items-center gap-1.5 text-xs text-primary">
            <span className="now-dot" aria-hidden />
            正在播放
          </span>
        )}
      </button>
    </li>
  );
}

export function RecentRow({
  item,
  index,
  active,
  busy,
  deleting,
  onPick,
  onDelete,
}: {
  item: SessionSummary;
  index: number;
  active: boolean;
  busy?: boolean;
  deleting?: boolean;
  onPick: () => void;
  onDelete: (scope: "single" | "collection") => void;
}) {
  const [confirmOpen, setConfirmOpen] = useState(false);

  const displayTitle =
    item.episode && !item.title.includes(item.episode)
      ? `${item.title} · ${item.episode}`
      : item.title;
  const subParts = [
    item.source_kind === "remote" ? "在线片源" : null,
    LANG_LABEL[item.language] ?? item.language.toUpperCase(),
    item.duration_ms > 0 ? formatDuration(item.duration_ms / 1000) : null,
    `${item.cue_count} 句`,
  ].filter(Boolean);

  const isManagedMedia =
    item.source_kind === "remote" ||
    Boolean(item.video_path && item.video_path.includes(".data"));
  const isPartOfCollection =
    item.source_kind === "remote" &&
    (Boolean(item.episode) || item.title.includes(" · "));

  return (
    <li className="group relative">
      <div
        className={cn(
          "source-row flex w-full items-center gap-2 pr-2",
          active && "source-row-active",
        )}
      >
        <button
          type="button"
          disabled={busy || deleting}
          onClick={onPick}
          aria-current={active || undefined}
          data-ocid={`source.recent.item.${index}`}
          className="flex min-w-0 flex-1 items-center gap-3 py-2.5 pl-3 text-left disabled:opacity-60"
        >
          <span className="min-w-0 flex-1">
            <span
              className={cn(
                "block truncate text-sm font-medium",
                active ? "text-primary" : "text-foreground",
              )}
            >
              {displayTitle}
            </span>
            <span className="mt-0.5 block truncate text-xs text-muted-foreground tabular">
              {subParts.join(" · ")}
            </span>
          </span>
          {(busy || deleting) && (
            <Loader2
              className="size-3.5 shrink-0 animate-spin text-primary"
              aria-hidden
            />
          )}
          {!confirmOpen && item.cache_hit && item.cue_count > 0 && (
            <Tooltip>
              <TooltipTrigger asChild>
                <span
                  className="inline-flex shrink-0 items-center text-primary/75"
                  aria-label="已缓存"
                >
                  <CircleCheck className="size-4" />
                </span>
              </TooltipTrigger>
              <TooltipContent side="left">已缓存</TooltipContent>
            </Tooltip>
          )}
          {!confirmOpen && active && (
            <span className="flex shrink-0 items-center gap-1.5 text-xs text-primary">
              <span className="now-dot" aria-hidden />
              正在播放
            </span>
          )}
        </button>

        {/* Safe Removal / Deletion Controls */}
        {confirmOpen ? (
          <div className="flex shrink-0 items-center gap-1 py-1 animate-fade-in">
            {isPartOfCollection ? (
              <>
                <button
                  type="button"
                  disabled={deleting}
                  data-ocid={`source.recent.delete_single.${index}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    setConfirmOpen(false);
                    onDelete("single");
                  }}
                  className="h-6 rounded bg-destructive/15 px-2 text-[11px] font-medium text-destructive transition-smooth hover:bg-destructive/25"
                >
                  仅删本集
                </button>
                <button
                  type="button"
                  disabled={deleting}
                  data-ocid={`source.recent.delete_collection.${index}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    setConfirmOpen(false);
                    onDelete("collection");
                  }}
                  className="h-6 rounded bg-destructive px-2 text-[11px] font-medium text-destructive-foreground transition-smooth hover:opacity-90"
                >
                  删整部合集
                </button>
              </>
            ) : (
              <button
                type="button"
                disabled={deleting}
                data-ocid={`source.recent.delete_confirm.${index}`}
                onClick={(e) => {
                  e.stopPropagation();
                  setConfirmOpen(false);
                  onDelete("single");
                }}
                className="h-6 rounded bg-destructive px-2 text-[11px] font-medium text-destructive-foreground transition-smooth hover:opacity-90"
              >
                确认删除
              </button>
            )}
            <button
              type="button"
              disabled={deleting}
              onClick={(e) => {
                e.stopPropagation();
                setConfirmOpen(false);
              }}
              className="h-6 rounded px-2 text-[11px] text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground"
            >
              取消
            </button>
          </div>
        ) : isManagedMedia ? (
          <button
            type="button"
            disabled={busy || deleting}
            aria-label="删除该在线片源及本地下载缓存"
            title="删除该在线片源及本地下载缓存（保留收藏词句与笔记）"
            data-ocid={`source.recent.delete.${index}`}
            onClick={(e) => {
              e.stopPropagation();
              setConfirmOpen(true);
            }}
            className="grid size-7 shrink-0 place-items-center rounded text-muted-foreground opacity-0 [@media(hover:none)]:opacity-75 transition-smooth hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100"
          >
            <Trash2 className="size-3.5" />
          </button>
        ) : (
          <button
            type="button"
            disabled={busy || deleting}
            aria-label="从最近观看移除"
            title="从最近观看移除（不删除剧库原文件与伴生缓存）"
            data-ocid={`source.recent.remove.${index}`}
            onClick={(e) => {
              e.stopPropagation();
              onDelete("single");
            }}
            className="grid size-7 shrink-0 place-items-center rounded text-muted-foreground opacity-0 [@media(hover:none)]:opacity-75 transition-smooth hover:bg-muted hover:text-foreground focus-visible:opacity-100 group-hover:opacity-100"
          >
            <X className="size-3.5" />
          </button>
        )}
      </div>
    </li>
  );
}

export function LibraryGroup({
  series,
  items,
  open,
  onToggle,
  activeVideoPath,
  busyKey,
  onPick,
  startIndex,
}: {
  series: string;
  items: MediaLibraryItem[];
  open: boolean;
  onToggle: () => void;
  activeVideoPath: string | null;
  busyKey: string | null;
  onPick: (item: MediaLibraryItem) => void;
  startIndex: number;
}) {
  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        data-ocid={`source.library.group.${startIndex}`}
        className="flex h-8 w-full items-center gap-1.5 rounded-md px-1.5 text-xs text-muted-foreground transition-smooth hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
      >
        <ChevronRight
          className={cn(
            "size-3.5 transition-transform duration-200",
            open && "rotate-90",
          )}
          aria-hidden
        />
        <span className="truncate">{series}</span>
        <span className="text-muted-foreground/60 tabular">{items.length}</span>
      </button>
      {open && (
        <ul className="space-y-0.5 pb-1">
          {items.map((it, i) => {
            const { file } = splitLibraryName(it.name);
            const isActive =
              Boolean(activeVideoPath) &&
              activeVideoPath?.toLowerCase() === it.video_path.toLowerCase();
            return (
              <Row
                key={it.video_path}
                title={file}
                sub={`${formatSize(it.size_bytes)} · ${
                  it.subtitle_paths.length
                    ? `${it.subtitle_paths.length} 个字幕`
                    : it.has_cache
                      ? "已缓存字幕"
                      : "无外挂字幕"
                }`}
                cached={it.has_cache}
                active={isActive}
                busy={busyKey === it.video_path}
                onClick={() => onPick(it)}
                ocid={`source.library.item.${startIndex + i}`}
              />
            );
          })}
        </ul>
      )}
    </li>
  );
}
