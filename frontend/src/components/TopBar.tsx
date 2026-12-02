import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import {
  BookOpen,
  BookOpenText,
  Bookmark,
  Check,
  ChevronDown,
  FolderOpen,
  Keyboard,
  Languages,
  Loader2,
  Moon,
  Settings,
  Sparkles,
  Sun,
} from "lucide-react";
import { useMemo, useState } from "react";
import { KomaLogo } from "./KomaLogo";
import { ToolButton } from "./ToolButton";

function showPrefixOf(name: string): string {
  const parts = name.split(" / ");
  return parts.length > 1 ? parts[0].trim() : "";
}

function shortEpisodeLabel(name: string): string {
  const parts = name.split(" / ");
  return parts[parts.length - 1] ?? name;
}

export function TopBar() {
  const theme = useSession((s) => s.theme);
  const setTheme = useSession((s) => s.setTheme);
  const sessionId = useSession((s) => s.sessionId);
  const sourceKind = useSession((s) => s.sourceKind);
  const title = useSession((s) => s.title);
  const episode = useSession((s) => s.episode);
  const localVideoPath = useSession((s) => s.localVideoPath);
  const onlineSiblings = useSession((s) => s.onlineSiblings);
  const cueCount = useSession((s) => s.data.cues.length);
  const cacheHit = useSession((s) => s.cacheHit);
  const enriched = useSession((s) => s.enriched);
  const enriching = useSession((s) => s.enriching);
  const translating = useSession((s) => s.translating);
  const missingTransCount = useSession(
    (s) =>
      s.data.cues.filter((c) => c.text.trim() && !c.translation.trim()).length,
  );
  const switchingEpisode = useSession((s) => s.switchingEpisode);
  const recentSessions = useSession((s) => s.recentSessions);
  const mediaLibrary = useSession((s) => s.mediaLibrary);
  const bookmarkCount = useSession((s) => Object.keys(s.bookmarks).length);

  const setOpen = useSession((s) => s.setOpen);
  const openSourceDialog = useSession((s) => s.openSourceDialog);
  const openRecentSession = useSession((s) => s.openRecentSession);
  const openLibraryItem = useSession((s) => s.openLibraryItem);
  const openOnlineSibling = useSession((s) => s.openOnlineSibling);
  const enrichCurrentSession = useSession((s) => s.enrichCurrentSession);
  const translateCurrentSession = useSession((s) => s.translateCurrentSession);

  const [switcherOpen, setSwitcherOpen] = useState(false);

  // Sibling episodes in the same local series folder (only when viewing a local mediaLibrary episode)
  const siblingEpisodes = useMemo(() => {
    if (sourceKind !== "local" || !localVideoPath || mediaLibrary.length === 0)
      return [];
    const currentItem = mediaLibrary.find(
      (m) => m.video_path.toLowerCase() === localVideoPath.toLowerCase(),
    );
    if (!currentItem) return [];
    const prefix = showPrefixOf(currentItem.name);
    if (!prefix) return [];
    return mediaLibrary
      .filter((m) => showPrefixOf(m.name) === prefix)
      .sort((a, b) => a.name.localeCompare(b.name, "zh-CN", { numeric: true }));
  }, [sourceKind, localVideoPath, mediaLibrary]);

  const hasOnlineCollection = sourceKind === "remote" && onlineSiblings.length > 1;
  const hasLocalCollection = siblingEpisodes.length > 1;

  const otherRecent = useMemo(() => {
    return recentSessions.filter((r) => r.session_id !== sessionId).slice(0, 8);
  }, [recentSessions, sessionId]);

  const hasQuickSwitch =
    hasOnlineCollection || hasLocalCollection || otherRecent.length > 0;
  const displayTitle = sessionId
    ? episode && !title.includes(episode)
      ? `${title} · ${episode}`
      : title
    : title;

  return (
    <header className="relative z-10 flex h-11 shrink-0 items-center justify-between seam-b bg-background px-4 lg:px-5">
      <div className="flex min-w-0 flex-1 items-center gap-2.5">
        <span className="flex shrink-0 items-center gap-2 text-foreground">
          <KomaLogo size={20} weight={1.35} variant={theme} />
          <span className="font-display text-[15px] font-medium tracking-wide">
            Koma
          </span>
        </span>
        <span className="hidden h-3.5 w-px bg-border dark:block" aria-hidden />

        {hasQuickSwitch ? (
          <Popover open={switcherOpen} onOpenChange={setSwitcherOpen}>
            <PopoverTrigger asChild>
              <button
                type="button"
                data-ocid="topbar.session_title"
                className="inline-flex max-w-[460px] items-center gap-1.5 rounded-md px-2 py-1 text-xs text-foreground transition-smooth hover:bg-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                <span className="truncate">{displayTitle}</span>
                {switchingEpisode ? (
                  <Loader2 className="size-3 shrink-0 animate-spin text-primary" />
                ) : (
                  <ChevronDown className="size-3.5 shrink-0 text-muted-foreground" />
                )}
              </button>
            </PopoverTrigger>
            <PopoverContent align="start" className="w-80 p-1.5">
              <div className="max-h-80 overflow-y-auto scrollbar-thin">
                {hasOnlineCollection && (
                  <div className="mb-1">
                    <div className="px-2.5 py-1.5 text-[11px] text-muted-foreground">
                      本剧选集（{onlineSiblings.length}）
                    </div>
                    {onlineSiblings.map((ep) => {
                      const active =
                        sessionId === ep.item_key ||
                        sessionId === `bili_${ep.item_key}`;
                      return (
                        <button
                          key={ep.item_key}
                          type="button"
                          onClick={() => {
                            setSwitcherOpen(false);
                            if (!active) void openOnlineSibling(ep);
                          }}
                          className={cn(
                            "flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-smooth",
                            active
                              ? "bg-primary/10 text-foreground"
                              : "text-foreground/90 hover:bg-secondary",
                          )}
                        >
                          <span className="flex min-w-0 items-center gap-2">
                            <Check
                              className={cn(
                                "size-3.5 shrink-0 text-primary",
                                !active && "opacity-0",
                              )}
                            />
                            <span className="w-7 shrink-0 font-mono text-[11px] text-muted-foreground">
                              P{ep.index}
                            </span>
                            <span className="truncate">{ep.title}</span>
                          </span>
                          {ep.cached && (
                            <span className="shrink-0 text-[10px] text-primary">
                              已缓存
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}

                {!hasOnlineCollection && hasLocalCollection && (
                  <div className="mb-1">
                    <div className="px-2.5 py-1.5 text-[11px] text-muted-foreground">
                      本剧选集（{siblingEpisodes.length}）
                    </div>
                    {siblingEpisodes.map((ep) => {
                      const active =
                        localVideoPath?.toLowerCase() ===
                        ep.video_path.toLowerCase();
                      return (
                        <button
                          key={ep.video_path}
                          type="button"
                          onClick={() => {
                            setSwitcherOpen(false);
                            if (!active) void openLibraryItem(ep);
                          }}
                          className={cn(
                            "flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-smooth",
                            active
                              ? "bg-primary/10 text-foreground"
                              : "text-foreground/90 hover:bg-secondary",
                          )}
                        >
                          <span className="flex min-w-0 items-center gap-2">
                            <Check
                              className={cn(
                                "size-3.5 shrink-0 text-primary",
                                !active && "opacity-0",
                              )}
                            />
                            <span className="truncate">
                              {shortEpisodeLabel(ep.name)}
                            </span>
                          </span>
                          {ep.has_cache && (
                            <span className="shrink-0 text-[10px] text-primary">
                              已缓存
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}

                {otherRecent.length > 0 && (
                  <div
                    className={cn(
                      (hasOnlineCollection || hasLocalCollection) &&
                        "seam-t pt-1",
                    )}
                  >
                    <div className="px-2.5 py-1.5 text-[11px] text-muted-foreground">
                      最近观看
                    </div>
                    {otherRecent.map((item) => (
                      <button
                        key={item.session_id}
                        type="button"
                        onClick={() => {
                          setSwitcherOpen(false);
                          void openRecentSession(item);
                        }}
                        className="flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs text-foreground/90 transition-smooth hover:bg-secondary"
                      >
                        <span className="truncate">{item.title}</span>
                        <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                          {item.language.toUpperCase()}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div className="mt-1 seam-t pt-1">
                <button
                  type="button"
                  onClick={() => {
                    setSwitcherOpen(false);
                    openSourceDialog("library");
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                >
                  <FolderOpen className="size-3.5" />
                  <span>浏览全部片源…</span>
                </button>
              </div>
            </PopoverContent>
          </Popover>
        ) : (
          <button
            type="button"
            data-ocid="topbar.session_title"
            onClick={() => openSourceDialog("library")}
            className="truncate rounded-md px-1.5 py-1 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
          >
            {displayTitle}
          </button>
        )}

        {sessionId && cacheHit && cueCount > 0 && (
          <span className="hidden shrink-0 rounded-sm bg-primary/10 px-1.5 py-0.5 text-[11px] text-primary sm:inline-block">
            已缓存
          </span>
        )}

        {sessionId && !enriched && !cacheHit && cueCount > 0 && (
          <button
            type="button"
            disabled={enriching}
            data-ocid="topbar.enrich.button"
            onClick={() => void enrichCurrentSession()}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted disabled:opacity-50"
          >
            {enriching ? (
              <Loader2 className="size-3 animate-spin text-primary" />
            ) : (
              <Sparkles className="size-3 text-primary" />
            )}
            <span>{enriching ? "处理中…" : "校准短语"}</span>
          </button>
        )}

        {sessionId && cueCount > 0 && missingTransCount >= Math.max(2, Math.ceil(cueCount * 0.25)) && (
          <button
            type="button"
            disabled={translating}
            data-ocid="topbar.translate.button"
            onClick={() => void translateCurrentSession()}
            title={`当前有 ${missingTransCount} 句台词缺少中文译文，点击批量补齐并写入缓存`}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted disabled:opacity-50"
          >
            {translating ? (
              <Loader2 className="size-3 animate-spin text-primary" />
            ) : (
              <Languages className="size-3 text-primary" />
            )}
            <span>{translating ? "翻译中…" : "补齐译文"}</span>
          </button>
        )}
      </div>

      <div className="flex shrink-0 items-center justify-end gap-1">
        <ToolButton
          label={theme === "dark" ? "切换为浅色" : "切换为深色"}
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          ocid="topbar.theme.toggle"
        >
          {theme === "dark" ? (
            <Moon className="size-4" />
          ) : (
            <Sun className="size-4" />
          )}
          <span className="hidden sm:inline">
            {theme === "dark" ? "深色" : "浅色"}
          </span>
        </ToolButton>

        <span
          className="mx-1 hidden h-3.5 w-px bg-border dark:block"
          aria-hidden
        />

        <button
          type="button"
          aria-label="文章精读"
          title="文章精读"
          data-ocid="topbar.article.open_modal_button"
          onClick={() => openSourceDialog("article")}
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <BookOpenText className="size-4" />
        </button>

        <button
          type="button"
          aria-label="语法"
          title="语法"
          data-ocid="topbar.grammar.open_modal_button"
          onClick={() => setOpen("grammarOpen", true)}
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <BookOpen className="size-4" />
        </button>

        <button
          type="button"
          aria-label="收藏与记录"
          title="收藏词句与学习记录"
          data-ocid="topbar.notebook.open_modal_button"
          onClick={() => setOpen("notebookOpen", true)}
          className="relative flex size-8 items-center justify-center rounded-md text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <Bookmark className="size-4" />
          {bookmarkCount > 0 && (
            <span
              className="absolute right-1.5 top-1.5 size-1.5 rounded-full bg-primary"
              aria-hidden
            />
          )}
        </button>

        <button
          type="button"
          aria-label="快捷键"
          title="快捷键"
          data-ocid="topbar.shortcuts.open_modal_button"
          onClick={() => setOpen("shortcutsOpen", true)}
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <Keyboard className="size-4" />
        </button>

        <button
          type="button"
          aria-label="设置"
          title="AI 与剧库设置"
          data-ocid="topbar.settings.open_modal_button"
          onClick={() => setOpen("settingsOpen", true)}
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <Settings className="size-4" />
        </button>

        <button
          type="button"
          data-ocid="topbar.source.open_modal_button"
          onClick={() => openSourceDialog("library")}
          className="flex h-8 items-center gap-1.5 rounded-md px-2.5 text-xs text-foreground transition-smooth hover:bg-secondary focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <FolderOpen className="size-3.5" />
          <span>片源</span>
        </button>
      </div>
    </header>
  );
}
