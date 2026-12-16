import { Switch } from "@/components/ui/switch";
import { useSession } from "@/store/useSession";
import type { MediaLibraryItem, SessionSummary } from "@/types/echo";
import { Loader2, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { LibraryGroup, RecentRow, splitLibraryName } from "./SourceRows";
import { GhostButton, Segmented } from "./parts";

type View = "recent" | "library";

const norm = (s: string) => s.toLowerCase().replace(/\s+/g, "");

export function ContinueWatching({ onDone }: { onDone: () => void }) {
  const activeSessionId = useSession((s) => s.sessionId);
  const activeVideoPath = useSession((s) => s.localVideoPath);
  const recentSessions = useSession((s) => s.recentSessions);
  const mediaLibrary = useSession((s) => s.mediaLibrary);
  const catalogLoading = useSession((s) => s.catalogLoading);
  const openRecentSession = useSession((s) => s.openRecentSession);
  const openLibraryItem = useSession((s) => s.openLibraryItem);
  const deleteSessionItem = useSession((s) => s.deleteSessionItem);
  const setOpen = useSession((s) => s.setOpen);

  const [view, setView] = useState<View>(
    recentSessions.length > 0 ? "recent" : "library",
  );
  const [userSwitchedView, setUserSwitchedView] = useState(false);
  const [query, setQuery] = useState("");
  const [cachedOnly, setCachedOnly] = useState(false);
  const [closed, setClosed] = useState<Record<string, true>>({});
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);

  useEffect(() => {
    if (!userSwitchedView) {
      setView(recentSessions.length > 0 ? "recent" : "library");
    }
  }, [recentSessions.length, userSwitchedView]);

  const q = norm(query);
  const hasFilter = Boolean(q) || (view === "library" && cachedOnly);

  const recent = useMemo(
    () =>
      recentSessions.filter(
        (r) => !q || norm(`${r.title}${r.episode ?? ""}`).includes(q),
      ),
    [recentSessions, q],
  );

  const groups = useMemo(() => {
    const map = new Map<string, MediaLibraryItem[]>();
    for (const it of mediaLibrary) {
      if (cachedOnly && !it.has_cache) continue;
      const { series, file } = splitLibraryName(it.name);
      if (q && !norm(`${series}${file}`).includes(q)) continue;
      map.set(series, [...(map.get(series) ?? []), it]);
    }
    const entries = [...map.entries()];
    for (const [, items] of entries) {
      items.sort((a, b) =>
        a.name.localeCompare(b.name, "zh-CN", { numeric: true }),
      );
    }
    entries.sort((a, b) => {
      const aCached = a[1].some((i) => i.has_cache);
      const bCached = b[1].some((i) => i.has_cache);
      if (aCached !== bCached) return aCached ? -1 : 1;
      return a[0].localeCompare(b[0], "zh-CN", { numeric: true });
    });
    return entries;
  }, [mediaLibrary, q, cachedOnly]);

  const pickRecent = async (item: SessionSummary) => {
    if (busyKey) return;
    if (item.session_id === activeSessionId) {
      onDone();
      return;
    }
    setBusyKey(item.session_id);
    try {
      await openRecentSession(item);
      onDone();
    } finally {
      setBusyKey(null);
    }
  };

  const pickLibrary = async (item: MediaLibraryItem) => {
    if (busyKey) return;
    if (
      activeVideoPath &&
      activeVideoPath.toLowerCase() === item.video_path.toLowerCase()
    ) {
      onDone();
      return;
    }
    setBusyKey(item.video_path);
    try {
      await openLibraryItem(item);
      onDone();
    } finally {
      setBusyKey(null);
    }
  };

  const empty = view === "recent" ? recent.length === 0 : groups.length === 0;
  let idx = 1;

  return (
    <section aria-label="片源列表" className="space-y-3">
      {/* Removed redundant static "继续观看" title; directly expose the two view options */}
      <div className="flex flex-wrap items-center gap-3">
        <Segmented
          label="片源视图"
          options={[
            { value: "recent", label: "最近观看" },
            { value: "library", label: "剧库" },
          ]}
          value={view}
          onChange={(v) => {
            setUserSwitchedView(true);
            setView(v);
          }}
          ocidPrefix="source.view"
        />
        <div className="ml-auto flex items-center gap-4">
          {view === "library" && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Switch
                id="source-cached-only"
                checked={cachedOnly}
                onCheckedChange={setCachedOnly}
                data-ocid="source.cached_only.switch"
              />
              <label htmlFor="source-cached-only" className="cursor-pointer">
                仅已缓存
              </label>
            </div>
          )}
          <div className="flex h-8 w-56 items-center gap-2 rounded-md bg-muted px-2.5 focus-within:ring-2 focus-within:ring-ring/50">
            <Search
              className="size-3.5 shrink-0 text-muted-foreground"
              aria-hidden
            />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索剧名或文件名"
              aria-label="搜索剧名或文件名"
              data-ocid="source.search_input"
              className="min-w-0 flex-1 bg-transparent text-xs text-foreground placeholder:text-muted-foreground focus:outline-none"
            />
          </div>
        </div>
      </div>

      {catalogLoading && recentSessions.length === 0 && mediaLibrary.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
          <Loader2 className="size-3.5 animate-spin text-primary" aria-hidden />
          正在扫描片源…
        </div>
      ) : empty ? (
        <div
          className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground"
          data-ocid="source.list.empty_state"
        >
          {hasFilter
            ? "没有匹配的片源"
            : view === "recent"
              ? "暂无最近观看记录"
              : "剧库目录暂无视频"}
          {hasFilter && (
            <GhostButton
              ocid="source.clear_filter.button"
              className="text-foreground"
              onClick={() => {
                setQuery("");
                setCachedOnly(false);
              }}
            >
              清除筛选
            </GhostButton>
          )}
          {!hasFilter && view === "library" && (
            <GhostButton
              ocid="source.change_media_root.button"
              className="text-foreground"
              onClick={() => setOpen("settingsOpen", true)}
            >
              更改剧库目录
            </GhostButton>
          )}
        </div>
      ) : view === "recent" ? (
        <ul className="space-y-0.5" data-ocid="source.recent.list">
          {recent.map((r, i) => (
            <RecentRow
              key={r.session_id}
              item={r}
              index={i + 1}
              active={r.session_id === activeSessionId}
              busy={busyKey === r.session_id}
              deleting={deletingKey === r.session_id}
              onPick={() => void pickRecent(r)}
              onDelete={(scope) => {
                setDeletingKey(r.session_id);
                void deleteSessionItem(r, scope).finally(() =>
                  setDeletingKey(null),
                );
              }}
            />
          ))}
        </ul>
      ) : (
        <ul className="space-y-1" data-ocid="source.library.list">
          {groups.map(([series, items], gi) => {
            const start = idx;
            idx += items.length;
            // Default: keep first cached group open, collapse large uncached groups unless searching
            const defaultClosed =
              !q &&
              groups.length > 2 &&
              gi > 0 &&
              !items.some(
                (it) =>
                  activeVideoPath &&
                  activeVideoPath.toLowerCase() === it.video_path.toLowerCase(),
              );
            const isOpen =
              series in closed ? !closed[series] : !defaultClosed;

            return (
              <LibraryGroup
                key={series}
                series={series}
                items={items}
                open={isOpen}
                onToggle={() =>
                  setClosed((c) => ({
                    ...c,
                    [series]: isOpen ? true : (undefined as unknown as true),
                  }))
                }
                activeVideoPath={activeVideoPath}
                busyKey={busyKey}
                onPick={(it) => void pickLibrary(it)}
                startIndex={start}
              />
            );
          })}
        </ul>
      )}
    </section>
  );
}
