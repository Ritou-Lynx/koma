import { echoApi } from "@/lib/api";
import { hasKanjiText } from "@/lib/romaji";
import { formatSize } from "@/lib/source";
import { cueIndexAt } from "@/lib/time";
import type {
  ActiveSelection,
  BookmarkItem,
  ChatMessageItem,
  Cue,
  DirectUpdateCueRequest,
  EchoCacheV1,
  FlashcardRating,
  MediaLibraryItem,
  OnlineEpisodeItem,
  PhraseChunk,
  RubyToken,
  SessionDetailResponse,
  SessionSummary,
  SourceKind,
  SurgicalOp,
  UpsertBookmarkRequest,
  WebSearchEvent,
  WebSearchMode,
  WordLookupResponse,
} from "@/types/echo";
import type {
  AutoPauseWindow,
  CueUndoEntry,
  PendingSurgicalPatch,
  SourceDialogTab,
  UIChatMessage,
} from "@/types/ui";
import { toast } from "sonner";
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

export const SPEEDS = [0.75, 1, 1.25] as const;

export const EMPTY_CACHE: EchoCacheV1 = {
  schema_version: "1.0",
  language: "ja",
  source_video: "",
  source_subtitle: "",
  subtitle_sha256: "",
  time_offset_ms: 0,
  generated_by: "",
  cues: [],
};

function defaultSelectionForCue(cue: Cue | undefined): ActiveSelection | null {
  if (!cue) return null;
  if (cue.phrases.length > 0) {
    return {
      kind: "phrase",
      cueIndex: cue.index,
      phraseIndex: 0,
      phrase: cue.phrases[0],
    };
  }
  return null;
}

export function bookmarkKey(language: string, surface: string): string {
  return `${language}:${surface.trim()}`;
}

export function wordCacheKey(
  sessionKey: string,
  cueIndex: number,
  surface: string,
  charStart: number,
): string {
  return `${sessionKey}:${cueIndex}:${surface}:${charStart}`;
}

export function cueDiscussionId(sKey: string, cue: Cue): string {
  return `${sKey}:${cue.line_hash || cue.index}`;
}

export function getThreadForCue(
  threads: Record<string, UIChatMessage[]>,
  sKey: string,
  cue: Cue | undefined,
): UIChatMessage[] {
  if (!cue) return [];
  if (cue.line_hash) {
    const byHash = threads[`${sKey}:${cue.line_hash}`];
    if (byHash && byHash.length > 0) return byHash;
  }
  return threads[`${sKey}:${cue.index}`] ?? [];
}

const PREFILL_ONLY_RE = /^追问(?:「.*」|这一句)：\s*$/;

let msgCounter = 0;
let activeAskAbort: AbortController | null = null;

export interface SessionState {
  // Session metadata & active EchoCacheV1
  sessionId: string | null;
  sourceKind: SourceKind;
  title: string;
  episode: string;
  mediaUrl: string | null;
  localVideoPath: string | null;
  localSubtitlePath: string | null;
  cachePath: string | null;
  cacheHit: boolean;
  enriched: boolean;
  enriching: boolean;
  translating: boolean;
  recomputingCueIdx: number | null;
  data: EchoCacheV1;

  // Catalog & playback resume memory
  recentSessions: SessionSummary[];
  mediaLibrary: MediaLibraryItem[];
  onlineCollectionTitle: string;
  onlineSiblings: OnlineEpisodeItem[];
  catalogLoading: boolean;
  switchingEpisode: boolean;
  lastSessionId: string | null;
  positions: Record<string, number>;

  // Stage & transport state
  videoError: string | null;
  videoDuration: number;
  currentTime: number;
  playing: boolean;
  rate: number;
  loop: boolean;
  blind: boolean;
  furigana: boolean;
  showTranslation: boolean;

  // Optional Auto-Pause (default OFF)
  autoPause: boolean;
  autoPauseWindow: AutoPauseWindow | null;

  stopAt: number | null;
  speakNonce: number;

  // Reading & lookup state
  selection: ActiveSelection | null;
  wordCache: Record<string, WordLookupResponse>;
  wordOfflineMap: Record<string, boolean>;
  wordLoadingKey: string | null;
  wordContextLoadingKey: string | null;
  bookmarks: Record<string, BookmarkItem>;

  // AI companion chat & prefill input state
  threads: Record<string, UIChatMessage[]>;
  aiStreamingThreadKey: string | null;
  aiDraft: string;
  aiFocusNonce: number;
  aiWebSearchMode: WebSearchMode;
  pendingPatch: PendingSurgicalPatch | null;
  proposingPatch: boolean;
  lastCueUndo: CueUndoEntry | null;

  // UI Chrome state
  aiOpen: boolean;
  sourceOpen: boolean;
  sourceTab: SourceDialogTab;
  shortcutsOpen: boolean;
  settingsOpen: boolean;
  notebookOpen: boolean;
  grammarOpen: boolean;
  theme: "dark" | "light";

  // Actions
  setTheme: (t: "dark" | "light") => void;
  bootstrapSession: () => Promise<void>;
  refreshCatalog: () => Promise<void>;
  openRecentSession: (item: SessionSummary) => Promise<void>;
  deleteSessionItem: (
    item: SessionSummary,
    scope?: "single" | "collection",
  ) => Promise<void>;
  openLibraryItem: (item: MediaLibraryItem) => Promise<void>;
  openOnlineSibling: (ep: OnlineEpisodeItem) => Promise<void>;
  applySessionDetail: (
    detail: SessionDetailResponse,
    opts?: { videoPath?: string | null; subtitlePath?: string | null },
  ) => void;
  applyCacheData: (
    cache: EchoCacheV1,
    meta?: {
      sessionId?: string | null;
      enriched?: boolean;
      cacheHit?: boolean;
      cachePath?: string | null;
    },
  ) => void;
  loadLocalBlobVideo: (blobUrl: string, fileName: string) => void;
  setVideoError: (msg: string | null) => void;
  setVideoDuration: (d: number) => void;
  setTime: (t: number) => void;
  seek: (t: number) => void;
  setPlaying: (p: boolean) => void;
  togglePlay: () => void;
  setRate: (r: number) => void;
  gotoCue: (idx: number) => void;
  stepCue: (delta: number) => void;
  syncActiveCue: (idx: number) => void;
  toggle: (
    key: "loop" | "blind" | "furigana" | "showTranslation" | "autoPause",
  ) => void;
  enterAutoPauseWindow: (win: AutoPauseWindow) => void;
  updateAutoPauseRemaining: (remainingSec: number) => void;
  clearAutoPauseWindow: (resumePlaying?: boolean) => void;

  selectPhrase: (cueIndex: number, phraseIndex: number) => void;
  selectWord: (
    cueIndex: number,
    surface: string,
    charStart: number,
    charEnd: number,
  ) => Promise<void>;
  clearSelection: () => void;
  nudgeSubtitleOffset: (deltaMs: number) => Promise<void>;
  toggleBookmark: (params: {
    surface: string;
    reading?: string;
    meaning?: string;
    cueText?: string;
    contextSurface?: string;
    usageNote?: string;
  }) => void;
  upsertBookmark: (payload: UpsertBookmarkRequest) => Promise<BookmarkItem | null>;
  removeBookmarkByKey: (key: string) => Promise<void>;
  reviewBookmarkCard: (key: string, rating: FlashcardRating) => Promise<void>;
  syncBookmarksFromServer: () => Promise<void>;
  recomputeCue: (
    cueIndex: number,
    opts?: {
      instruction?: string;
      discussion?: ChatMessageItem[];
      recordFeedback?: boolean;
    },
  ) => Promise<void>;
  applyDiscussionToCue: (cueIndex: number, instruction?: string) => Promise<void>;
  updateCueTokens: (cueIndex: number, tokens: Cue["tokens"]) => Promise<void>;
  directUpdateCue: (
    cueIndex: number,
    payload: DirectUpdateCueRequest,
    opts?: { successMessage?: string },
  ) => Promise<void>;
  proposePatchForCue: (cueIndex: number, instruction?: string) => Promise<void>;
  togglePatchOp: (opId: string) => void;
  dismissPendingPatch: () => void;
  applySelectedPatchOps: (
    cueIndex: number,
    selectedOps: SurgicalOp[],
  ) => Promise<void>;
  undoLastCueEdit: () => Promise<void>;
  clearCueDiscussion: (cueIndex: number) => void;
  enrichCurrentSession: () => Promise<void>;
  translateCurrentSession: () => Promise<void>;

  setAiDraft: (draft: string) => void;
  setAiWebSearchMode: (mode: WebSearchMode) => void;
  prefillAskInput: (surface?: string | null) => void;
  askAI: (question: string) => Promise<void>;
  setOpen: (
    key:
      | "aiOpen"
      | "sourceOpen"
      | "shortcutsOpen"
      | "settingsOpen"
      | "notebookOpen"
      | "grammarOpen",
    v: boolean,
  ) => void;
  openSourceDialog: (tab?: SourceDialogTab) => void;
}

export function sessionKeyOf(
  s: Pick<SessionState, "sessionId" | "title">,
): string {
  return s.sessionId || s.title || "local-preview";
}

export function durationOf(
  s: Pick<SessionState, "videoDuration" | "data" | "mediaUrl">,
): number {
  if (s.mediaUrl && s.videoDuration > 0) {
    return s.videoDuration;
  }
  const cues = s.data.cues;
  if (cues.length > 0) {
    return Math.max(s.videoDuration, cues[cues.length - 1].end_ms / 1000 + 2);
  }
  return s.videoDuration || 0;
}

let lastPosSaveAt = 0;

export const useSession = create<SessionState>()(
  persist(
    (set, get) => ({
      sessionId: null,
      sourceKind: "local",
      title: "未载入片源",
      episode: "",
      mediaUrl: null,
      localVideoPath: null,
      localSubtitlePath: null,
      cachePath: null,
      cacheHit: false,
      enriched: false,
      enriching: false,
      translating: false,
      recomputingCueIdx: null,
      data: EMPTY_CACHE,

      recentSessions: [],
      mediaLibrary: [],
      onlineCollectionTitle: "",
      onlineSiblings: [],
      catalogLoading: false,
      switchingEpisode: false,
      lastSessionId: null,
      positions: {},

      videoError: null,
      videoDuration: 0,
      currentTime: 0,
      playing: false,
      rate: 1,
      loop: false,
      blind: false,
      furigana: true,
      showTranslation: true,

      autoPause: false,
      autoPauseWindow: null,

      stopAt: null,
      speakNonce: 0,

      selection: null,
      wordCache: {},
      wordOfflineMap: {},
      wordLoadingKey: null,
      wordContextLoadingKey: null,
      bookmarks: {},

      threads: {},
      aiStreamingThreadKey: null,
      aiDraft: "",
      aiFocusNonce: 0,
      aiWebSearchMode: "auto",
      pendingPatch: null,
      proposingPatch: false,
      lastCueUndo: null,

      aiOpen: typeof window !== "undefined" ? window.innerWidth >= 1280 : true,
      sourceOpen: false,
      sourceTab: "library",
      shortcutsOpen: false,
      settingsOpen: false,
      notebookOpen: false,
      grammarOpen: false,
      theme: "light",

      setTheme: (theme) => {
        if (typeof document !== "undefined") {
          const el = document.documentElement;
          el.classList.add("theme-switching");
          el.classList.toggle("dark", theme === "dark");
          const metaTheme = document.querySelector('meta[name="theme-color"]');
          if (metaTheme) {
            metaTheme.setAttribute(
              "content",
              theme === "dark" ? "#100E0B" : "#FAFAF9",
            );
          }
          void window.pywebview?.api?.set_theme?.(theme);
          // Force synchronous style recalc while transitions are suppressed so all panels paint together
          void el.offsetHeight;
          requestAnimationFrame(() => {
            requestAnimationFrame(() => {
              el.classList.remove("theme-switching");
            });
          });
        }
        set({ theme });
      },

      refreshCatalog: async () => {
        set({ catalogLoading: true });
        try {
          const res = await echoApi.listSessions();
          set({
            recentSessions: res.recent_sessions ?? [],
            mediaLibrary: res.media_library ?? [],
            catalogLoading: false,
          });
        } catch {
          set({ catalogLoading: false });
        }
      },

      bootstrapSession: async () => {
        set({ catalogLoading: true });
        try {
          const res = await echoApi.listSessions();
          const recent = res.recent_sessions ?? [];
          const library = res.media_library ?? [];
          set({
            recentSessions: recent,
            mediaLibrary: library,
            catalogLoading: false,
          });
          void get().syncBookmarksFromServer();

          const curr = get();
          if (curr.sessionId || curr.data.cues.length > 0) return;

          const targetSummary =
            (curr.lastSessionId
              ? recent.find((r) => r.session_id === curr.lastSessionId)
              : undefined) ?? recent[0];

          if (targetSummary) {
            await get().openRecentSession(targetSummary);
          }
        } catch {
          set({ catalogLoading: false });
        }
      },

      openRecentSession: async (item) => {
        set({ switchingEpisode: true });
        try {
          let detail: SessionDetailResponse;
          try {
            detail = await echoApi.getSession(item.session_id);
          } catch {
            detail = await echoApi.loadSession({
              video_path: item.video_path ?? null,
              subtitle_path: item.subtitle_path ?? null,
              cache_path: item.cache_path ?? null,
              language: item.language,
            });
          }
          get().applySessionDetail(detail, {
            videoPath:
              item.source_kind === "local" ? (item.video_path ?? null) : null,
            subtitlePath:
              item.source_kind === "local" ? (item.subtitle_path ?? null) : null,
          });
        } catch (err) {
          toast.error(err instanceof Error ? err.message : "载入剧集失败");
        } finally {
          set({ switchingEpisode: false });
        }
      },

      deleteSessionItem: async (item, scope = "single") => {
        try {
          const res = await echoApi.deleteSession(item.session_id, scope);
          const removedSet = new Set(
            res.deleted_session_ids.length > 0
              ? res.deleted_session_ids
              : [item.session_id],
          );

          const curr = get();
          const nextRecent = curr.recentSessions.filter(
            (r) => !removedSet.has(r.session_id),
          );
          const nextPositions = { ...curr.positions };
          for (const rid of removedSet) {
            delete nextPositions[rid];
          }
          const nextThreads: typeof curr.threads = {};
          for (const [tKey, msgs] of Object.entries(curr.threads)) {
            const prefix = tKey.split(":")[0] ?? "";
            if (!removedSet.has(prefix)) {
              nextThreads[tKey] = msgs;
            }
          }
          const nextSiblings = curr.onlineSiblings.filter(
            (ep) =>
              !removedSet.has(ep.item_key) &&
              !removedSet.has(`bili_${ep.item_key}`),
          );

          const wasActive =
            curr.sessionId !== null && removedSet.has(curr.sessionId);

          set({
            recentSessions: nextRecent,
            positions: nextPositions,
            threads: nextThreads,
            onlineSiblings: scope === "collection" ? [] : nextSiblings,
            ...(wasActive
              ? {
                  sessionId: null,
                  lastSessionId: nextRecent[0]?.session_id ?? null,
                  sourceKind: "local" as const,
                  title: "未载入片源",
                  episode: "",
                  mediaUrl: null,
                  localVideoPath: null,
                  localSubtitlePath: null,
                  onlineCollectionTitle: "",
                  onlineSiblings: [],
                  cachePath: null,
                  cacheHit: false,
                  enriched: false,
                  enriching: false,
                  translating: false,
                  recomputingCueIdx: null,
                  data: EMPTY_CACHE,
                  videoError: null,
                  videoDuration: 0,
                  currentTime: 0,
                  playing: false,
                  autoPauseWindow: null,
                  stopAt: null,
                  selection: null,
                  pendingPatch: null,
                  proposingPatch: false,
                  lastCueUndo: null,
                }
              : {}),
          });

          if (wasActive && nextRecent[0]) {
            await get().openRecentSession(nextRecent[0]);
          }

          if (res.freed_bytes > 0) {
            toast.success(
              scope === "collection"
                ? `已删除整部合集并释放 ${formatSize(res.freed_bytes)} 缓存空间`
                : `已删除片源并释放 ${formatSize(res.freed_bytes)} 缓存空间`,
            );
          } else {
            toast.success(
              scope === "collection" ? "已移除整部在线合集" : "已从最近观看移除",
            );
          }
        } catch (err) {
          toast.error(err instanceof Error ? err.message : "移除片源失败");
        }
      },

      openLibraryItem: async (item) => {
        set({ switchingEpisode: true });
        try {
          const detail = await echoApi.loadSession({
            video_path: item.video_path,
            subtitle_path: item.subtitle_paths[0] ?? null,
            cache_path: item.cache_path ?? null,
          });
          get().applySessionDetail(detail, {
            videoPath: item.video_path,
            subtitlePath: item.subtitle_paths[0] ?? null,
          });
          void get().refreshCatalog();
        } catch (err) {
          toast.error(err instanceof Error ? err.message : "载入视频失败");
        } finally {
          set({ switchingEpisode: false });
        }
      },

      openOnlineSibling: async (ep) => {
        const s = get();
        set({ switchingEpisode: true });
        try {
          const detail = await echoApi.loadUrlSource({
            url: ep.url,
            language: s.data.language,
            bvid: ep.bvid ?? null,
            cid: ep.cid ?? null,
            page: ep.page,
            episode_title: ep.title,
            collection_title: s.onlineCollectionTitle || null,
          });
          get().applySessionDetail(detail);
          void get().refreshCatalog();
          if (detail.warnings?.length && detail.data.cues.length === 0) {
            toast.info(detail.warnings[0]);
          }
        } catch (err) {
          toast.error(err instanceof Error ? err.message : "切换在线剧集失败");
        } finally {
          set({ switchingEpisode: false });
        }
      },

      applySessionDetail: (detail, opts) => {
        const prev = get();
        if (prev.mediaUrl?.startsWith("blob:")) {
          URL.revokeObjectURL(prev.mediaUrl);
        }
        // Save outgoing session's current timestamp before switching
        const updatedPositions = { ...prev.positions };
        if (prev.sessionId && prev.currentTime > 1) {
          updatedPositions[prev.sessionId] = prev.currentTime;
        }

        const cues = detail.data.cues ?? [];
        const savedTime = updatedPositions[detail.session_id];
        const startSec =
          typeof savedTime === "number" && savedTime > 0
            ? savedTime
            : cues[0]
              ? cues[0].start_ms / 1000
              : 0;
        const activeIdx = Math.max(0, cueIndexAt(cues, startSec));
        const activeCue = cues[activeIdx] ?? cues[0];

        set({
          sessionId: detail.session_id,
          lastSessionId: detail.session_id,
          positions: updatedPositions,
          sourceKind: detail.source_kind,
          title: detail.title || detail.data.source_video || "未命名片源",
          episode: detail.episode || "",
          mediaUrl: detail.media_url ?? null,
          localVideoPath:
            detail.source_kind === "local" ? (opts?.videoPath ?? null) : null,
          localSubtitlePath:
            detail.source_kind === "local" ? (opts?.subtitlePath ?? null) : null,
          onlineCollectionTitle: detail.collection_title ?? "",
          onlineSiblings: detail.siblings ?? [],
          cachePath: detail.cache_path ?? null,
          cacheHit: detail.cache_hit && cues.length > 0,
          enriched: detail.enriched,
          enriching: false,
          translating: false,
          recomputingCueIdx: null,
          data: detail.data,
          videoError: null,
          videoDuration: 0,
          currentTime: startSec,
          playing: false,
          autoPauseWindow: null,
          stopAt: null,
          selection: defaultSelectionForCue(activeCue),
          speakNonce: prev.speakNonce + 1,
          pendingPatch: null,
          proposingPatch: false,
          lastCueUndo: null,
        });

        echoApi.postStudyEvent({
          event_type: "episode_open",
          session_id: detail.session_id,
          language: detail.data.language,
          payload: { title: detail.title, cache_hit: detail.cache_hit },
        });

        if (detail.session_id) {
          const targetSessionId = detail.session_id;
          const sKey = sessionKeyOf({
            sessionId: targetSessionId,
            title: detail.title || detail.data.source_video || "未命名片源",
          });
          const validHashes = new Set(
            cues.map((c) => c.line_hash).filter((h): h is string => Boolean(h)),
          );
          void echoApi
            .getCueDiscussions(targetSessionId)
            .then((res) => {
              if (get().sessionId !== targetSessionId) return;
              const entries = Object.entries(res.threads ?? {});
              if (entries.length === 0) return;
              set((curr) => {
                if (curr.sessionId !== targetSessionId) return curr;
                const nextThreads = { ...curr.threads };
                let changed = false;
                for (const [lineHash, msgs] of entries) {
                  if (!msgs || msgs.length === 0) continue;
                  if (validHashes.size > 0 && !validHashes.has(lineHash)) continue;
                  const key = `${sKey}:${lineHash}`;
                  if (nextThreads[key] && nextThreads[key].length > 0) continue;
                  nextThreads[key] = msgs.map((m) => {
                    msgCounter += 1;
                    return {
                      id: `msg-${msgCounter}-${m.role === "user" ? "u" : "a"}`,
                      role: m.role,
                      text: m.text,
                    };
                  });
                  changed = true;
                }
                return changed ? { threads: nextThreads } : curr;
              });
            })
            .catch(() => {
              // Ignore offline discussion fetch errors
            });
        }
      },

      applyCacheData: (cache, meta) => {
        const prev = get();
        const cues = cache.cues ?? [];
        const activeIdx = Math.max(0, cueIndexAt(cues, prev.currentTime));
        const activeCue = cues[activeIdx] ?? cues[0];
        set({
          sessionId:
            meta?.sessionId !== undefined ? meta.sessionId : prev.sessionId,
          data: cache,
          enriched: meta?.enriched ?? prev.enriched,
          cacheHit: meta?.cacheHit ?? prev.cacheHit,
          cachePath:
            meta?.cachePath !== undefined ? meta.cachePath : prev.cachePath,
          selection: defaultSelectionForCue(activeCue),
          autoPauseWindow: null,
        });
      },

      loadLocalBlobVideo: (blobUrl, fileName) => {
        const prev = get();
        if (prev.mediaUrl?.startsWith("blob:")) {
          URL.revokeObjectURL(prev.mediaUrl);
        }
        set({
          sessionId: null,
          sourceKind: "local",
          title: fileName,
          episode: "",
          mediaUrl: blobUrl,
          localVideoPath: null,
          onlineCollectionTitle: "",
          onlineSiblings: [],
          cacheHit: false,
          enriched: false,
          data: EMPTY_CACHE,
          selection: null,
          videoError: null,
          videoDuration: 0,
          currentTime: 0,
          playing: false,
          autoPauseWindow: null,
          stopAt: null,
          speakNonce: prev.speakNonce + 1,
          pendingPatch: null,
          proposingPatch: false,
          lastCueUndo: null,
        });
      },

      setVideoError: (msg) =>
        set({ videoError: msg, playing: false, autoPauseWindow: null }),
      setVideoDuration: (d) => set({ videoDuration: d }),

      setTime: (t) => {
        const s = get();
        const now = performance.now();
        if (s.sessionId && now - lastPosSaveAt > 2000) {
          lastPosSaveAt = now;
          set({
            currentTime: t,
            positions: { ...s.positions, [s.sessionId]: t },
          });
        } else {
          set({ currentTime: t });
        }
      },

      seek: (t) => {
        const s = get();
        const max = durationOf(s) || Math.max(0, t);
        const clamped = Math.min(Math.max(0, t), max);
        set({
          currentTime: clamped,
          positions: s.sessionId
            ? { ...s.positions, [s.sessionId]: clamped }
            : s.positions,
          autoPauseWindow: null,
          stopAt: null,
          speakNonce: s.speakNonce + 1,
        });
      },

      setPlaying: (p) =>
        set(
          p
            ? { playing: true, autoPauseWindow: null }
            : { playing: false, stopAt: null },
        ),

      togglePlay: () => {
        const s = get();
        if (!s.mediaUrl && s.data.cues.length === 0) return;

        // Pressing Space during the silent shadowing pause simply cancels the timer and stays paused
        if (s.autoPauseWindow) {
          set({ playing: false, autoPauseWindow: null, stopAt: null });
          return;
        }

        const dur = durationOf(s);
        if (!s.playing && dur > 0 && s.currentTime >= dur - 0.05) {
          const first = s.data.cues[0];
          set({
            currentTime: s.mediaUrl ? 0 : first ? first.start_ms / 1000 : 0,
            speakNonce: s.speakNonce + 1,
          });
        }
        set({ playing: !s.playing, stopAt: null });
      },

      setRate: (rate) => set({ rate }),

      gotoCue: (idx) => {
        const s = get();
        const cues = s.data.cues;
        if (cues.length === 0) return;
        const clamped = Math.min(Math.max(0, idx), cues.length - 1);
        const target = cues[clamped];
        const nextSec = target.start_ms / 1000;
        set({
          currentTime: nextSec,
          positions: s.sessionId
            ? { ...s.positions, [s.sessionId]: nextSec }
            : s.positions,
          autoPauseWindow: null,
          stopAt: null,
          selection: defaultSelectionForCue(target),
          speakNonce: s.speakNonce + 1,
        });
      },

      stepCue: (delta) => {
        const s = get();
        const cues = s.data.cues;
        if (cues.length === 0) return;
        const wasInPauseWindow = Boolean(s.autoPauseWindow);
        const cur = Math.max(0, cueIndexAt(cues, s.currentTime));
        const next = Math.min(Math.max(0, cur + delta), cues.length - 1);
        const target = cues[next];
        const nextSec = target.start_ms / 1000;
        set({
          currentTime: nextSec,
          positions: s.sessionId
            ? { ...s.positions, [s.sessionId]: nextSec }
            : s.positions,
          playing: s.playing || wasInPauseWindow,
          autoPauseWindow: null,
          stopAt: null,
          selection: defaultSelectionForCue(target),
          speakNonce: s.speakNonce + 1,
        });
      },

      syncActiveCue: (idx) => {
        const s = get();
        const cue = s.data.cues[idx];
        if (!cue) return;
        if (s.selection?.cueIndex === cue.index) return;
        set({ selection: defaultSelectionForCue(cue) });
      },

      toggle: (key) => {
        const s = get();
        if (key === "autoPause") {
          const next = !s.autoPause;
          const shouldResume = !next && Boolean(s.autoPauseWindow);
          set({
            autoPause: next,
            autoPauseWindow: null,
            playing: shouldResume ? true : s.playing,
          });
          return;
        }
        set({ [key]: !s[key] } as Pick<SessionState, typeof key>);
      },

      enterAutoPauseWindow: (win) => {
        set({ playing: false, autoPauseWindow: win });
      },

      updateAutoPauseRemaining: (remainingSec) => {
        const win = get().autoPauseWindow;
        if (!win) return;
        set({ autoPauseWindow: { ...win, remainingSec } });
      },

      clearAutoPauseWindow: (resumePlaying = false) => {
        const s = get();
        if (resumePlaying && s.loop && s.autoPauseWindow) {
          const cue = s.data.cues[s.autoPauseWindow.cueIndex];
          if (cue) {
            set({
              autoPauseWindow: null,
              currentTime: cue.start_ms / 1000,
              playing: true,
              speakNonce: s.speakNonce + 1,
            });
            return;
          }
        }
        set({
          autoPauseWindow: null,
          playing: resumePlaying ? true : s.playing,
        });
      },

      selectPhrase: (cueIndex, phraseIndex) => {
        const s = get();
        const cue =
          s.data.cues.find((c) => c.index === cueIndex) ?? s.data.cues[cueIndex];
        const phrase = cue?.phrases[phraseIndex];
        if (!cue || !phrase) return;
        const nextDraft = PREFILL_ONLY_RE.test(s.aiDraft)
          ? `追问「${phrase.surface}」：`
          : s.aiDraft;
        set({
          selection: {
            kind: "phrase",
            cueIndex: cue.index,
            phraseIndex,
            phrase,
          },
          aiDraft: nextDraft,
          ...(!s.mediaUrl ? { currentTime: cue.start_ms / 1000 } : {}),
        });
        echoApi.postStudyEvent({
          event_type: "phrase_click",
          session_id: s.sessionId,
          language: s.data.language,
          surface: phrase.surface,
          reading: phrase.reading,
          meaning: phrase.meaning_zh,
          cue_text: cue.text,
        });
      },

      selectWord: async (cueIndex, surface, charStart, charEnd) => {
        const s = get();
        const cue =
          s.data.cues.find((c) => c.index === cueIndex) ?? s.data.cues[cueIndex];
        if (!cue) return;

        const nextDraft = PREFILL_ONLY_RE.test(s.aiDraft)
          ? `追问「${surface}」：`
          : s.aiDraft;
        set({
          selection: {
            kind: "word",
            cueIndex: cue.index,
            surface,
            charStart,
            charEnd,
          },
          aiDraft: nextDraft,
          ...(!s.mediaUrl ? { currentTime: cue.start_ms / 1000 } : {}),
        });

        const sKey = sessionKeyOf(s);
        const cKey = wordCacheKey(sKey, cue.index, surface, charStart);
        const cachedEntry = s.wordCache[cKey];
        if (cachedEntry?.context_meaning_zh) {
          return;
        }

        if (!cachedEntry) {
          set({ wordLoadingKey: cKey });
        }

        try {
          // Stage 1: Mandatory instant local dictionary & SQLite cache lookup (<10ms)
          const localResult =
            cachedEntry ??
            (await echoApi.lookupWord({
              session_id: s.sessionId,
              language: s.data.language,
              cue_index: cue.index,
              cue_text: cue.text,
              cue_translation: cue.translation,
              surface,
              char_start: charStart,
              char_end: charEnd,
              include_context: false,
              record_event: true,
            }));

          const alreadyHasContext = Boolean(localResult.context_meaning_zh);
          set((curr) => ({
            wordCache: { ...curr.wordCache, [cKey]: localResult },
            wordOfflineMap: { ...curr.wordOfflineMap, [cKey]: false },
            wordLoadingKey:
              curr.wordLoadingKey === cKey ? null : curr.wordLoadingKey,
            wordContextLoadingKey: alreadyHasContext ? null : cKey,
          }));

          if (alreadyHasContext) {
            return;
          }

          // Stage 2: Async AI contextual meaning supplement (non-blocking, auto-persisted in SQLite)
          try {
            const ctxResult = await echoApi.lookupWord({
              session_id: s.sessionId,
              language: s.data.language,
              cue_index: cue.index,
              cue_text: cue.text,
              cue_translation: cue.translation,
              surface,
              char_start: charStart,
              char_end: charEnd,
              include_context: true,
              record_event: false,
            });
            set((curr) => ({
              wordCache: {
                ...curr.wordCache,
                [cKey]: {
                  ...localResult,
                  ...ctxResult,
                  dict_meanings:
                    localResult.dict_meanings.length > 0
                      ? localResult.dict_meanings
                      : ctxResult.dict_meanings,
                },
              },
              wordContextLoadingKey:
                curr.wordContextLoadingKey === cKey
                  ? null
                  : curr.wordContextLoadingKey,
            }));
          } catch {
            set((curr) => ({
              wordContextLoadingKey:
                curr.wordContextLoadingKey === cKey
                  ? null
                  : curr.wordContextLoadingKey,
            }));
          }
        } catch {
          const fallback: WordLookupResponse = {
            surface,
            lemma: surface,
            reading: "",
            romaji_or_ipa: "",
            pos: "",
            dict_meanings: [],
            context_meaning_zh: null,
            context_note: null,
            provider: "offline",
          };
          set((curr) => ({
            wordCache: { ...curr.wordCache, [cKey]: fallback },
            wordOfflineMap: { ...curr.wordOfflineMap, [cKey]: true },
            wordLoadingKey:
              curr.wordLoadingKey === cKey ? null : curr.wordLoadingKey,
            wordContextLoadingKey: null,
          }));
        }
      },

      clearSelection: () => {
        const s = get();
        const nextDraft = PREFILL_ONLY_RE.test(s.aiDraft) ? "" : s.aiDraft;
        set({ selection: null, aiDraft: nextDraft });
      },

      nudgeSubtitleOffset: async (deltaMs) => {
        const s = get();
        if (s.data.cues.length === 0) return;

        if (s.sessionId) {
          try {
            const res = await echoApi.alignSubtitle({
              session_id: s.sessionId,
              video_path: s.localVideoPath,
              auto_align: false,
              manual_offset_ms: deltaMs,
            });
            get().applyCacheData(res.data, {
              sessionId: res.session_id,
              cachePath: res.cache_path ?? s.cachePath,
            });
            return;
          } catch (err) {
            toast.error(err instanceof Error ? err.message : "调整字幕偏移失败");
            return;
          }
        }

        // Pure frontend shift fallback if not bound to backend session
        const shiftedCues = s.data.cues.map((c) => ({
          ...c,
          start_ms: Math.max(0, c.start_ms + deltaMs),
          end_ms: Math.max(50, c.end_ms + deltaMs),
        }));
        set({
          data: {
            ...s.data,
            time_offset_ms: (s.data.time_offset_ms ?? 0) + deltaMs,
            cues: shiftedCues,
          },
        });
      },

      toggleBookmark: ({
        surface,
        reading = "",
        meaning = "",
        cueText = "",
        contextSurface = "",
        usageNote = "",
      }) => {
        const s = get();
        const lang = s.data.language;
        const key = bookmarkKey(lang, surface);
        const nextBookmarks = { ...s.bookmarks };
        const willBookmark = !nextBookmarks[key];

        if (willBookmark) {
          nextBookmarks[key] = {
            key,
            language: lang,
            surface,
            reading,
            meaning,
            cue_text: cueText,
            ...(contextSurface ? { context_surface: contextSurface } : {}),
            ...(usageNote ? { usage_note: usageNote } : {}),
            created_at: new Date().toISOString(),
          };
        } else {
          delete nextBookmarks[key];
        }

        set({ bookmarks: nextBookmarks });
        echoApi.postStudyEvent({
          event_type: "bookmark_toggle",
          session_id: s.sessionId,
          language: lang,
          surface,
          reading,
          meaning,
          cue_text: cueText,
          context_surface: contextSurface || undefined,
          usage_note: usageNote || undefined,
          bookmarked: willBookmark,
        });
      },

      upsertBookmark: async (payload) => {
        const s = get();
        const surface = payload.surface.trim();
        if (!surface) return null;
        const key = bookmarkKey(payload.language, surface);
        const existing = s.bookmarks[key];

        let nextNote = existing?.usage_note ?? "";
        if (payload.replace_usage_note) {
          nextNote = (payload.usage_note ?? "").trim();
        } else {
          const incomingBase = (payload.usage_note ?? "").trim();
          if (incomingBase) {
            if (!nextNote) {
              nextNote = incomingBase;
            } else if (!nextNote.includes(incomingBase)) {
              nextNote = `${nextNote}\n${incomingBase}`;
            }
          }
          const incomingAppend = (payload.append_note ?? "").trim();
          if (incomingAppend) {
            if (!nextNote) {
              nextNote = incomingAppend;
            } else if (!nextNote.includes(incomingAppend)) {
              nextNote = `${nextNote}\n${incomingAppend}`;
            }
          }
        }

        const optimistic: BookmarkItem = {
          ...(existing ?? {}),
          key,
          language: payload.language,
          surface,
          reading: payload.reading?.trim() || existing?.reading || "",
          meaning: payload.meaning?.trim() || existing?.meaning || "",
          cue_text: payload.cue_text?.trim() || existing?.cue_text || "",
          context_surface:
            payload.context_surface?.trim() || existing?.context_surface || undefined,
          usage_note: nextNote || undefined,
          created_at: existing?.created_at || new Date().toISOString(),
        };

        set((curr) => ({
          bookmarks: { ...curr.bookmarks, [key]: optimistic },
        }));

        try {
          const res = await echoApi.upsertBookmark({
            ...payload,
            surface,
          });
          if (Array.isArray(res.bookmarks)) {
            const nextMap: Record<string, BookmarkItem> = {};
            for (const b of res.bookmarks) {
              nextMap[b.key] = b;
            }
            set({ bookmarks: nextMap });
          } else if (res.item) {
            set((curr) => ({
              bookmarks: { ...curr.bookmarks, [res.item.key]: res.item },
            }));
          }
          return res.item ?? optimistic;
        } catch {
          return optimistic;
        }
      },

      removeBookmarkByKey: async (key) => {
        const s = get();
        const nextBookmarks = { ...s.bookmarks };
        delete nextBookmarks[key];
        set({ bookmarks: nextBookmarks });
        try {
          await echoApi.removeBookmark(key);
        } catch {
          // Ignore offline errors; local store already updated
        }
      },

      reviewBookmarkCard: async (key, rating) => {
        const s = get();
        const existing = s.bookmarks[key];
        if (!existing) return;

        // Optimistic forgetting-curve update for 0ms swipe responsiveness
        const now = Date.now();
        const prevReps = existing.srs_reps ?? 0;
        const prevIvl = existing.srs_interval_days ?? 0;
        const prevEase = existing.srs_ease ?? 2.5;
        let nextReps = prevReps;
        let nextIvl = prevIvl;
        let nextEase = prevEase;
        let nextDueMs = now;

        if (rating === "again") {
          nextReps = 0;
          nextIvl = 0;
          nextEase = Math.max(1.3, Number((prevEase - 0.2).toFixed(2)));
          nextDueMs = now + 10 * 60 * 1000;
        } else if (rating === "hard") {
          nextEase = Math.max(1.3, Number((prevEase - 0.15).toFixed(2)));
          if (prevReps <= 0 || prevIvl < 1) {
            nextReps = 1;
            nextIvl = 1;
          } else {
            nextReps = prevReps;
            nextIvl = Number(Math.max(1, prevIvl * 1.2).toFixed(1));
          }
          nextDueMs = now + nextIvl * 86400 * 1000;
        } else {
          nextEase = Math.min(3.0, Number((prevEase + 0.05).toFixed(2)));
          nextReps = prevReps + 1;
          if (nextReps === 1) nextIvl = 1;
          else if (nextReps === 2) nextIvl = 3;
          else if (nextReps === 3) nextIvl = 7;
          else nextIvl = Number(Math.min(180, Math.max(7, prevIvl) * nextEase).toFixed(1));
          nextDueMs = now + nextIvl * 86400 * 1000;
        }

        const optimistic: BookmarkItem = {
          ...existing,
          srs_reps: nextReps,
          srs_interval_days: nextIvl,
          srs_ease: nextEase,
          next_review_at: new Date(nextDueMs).toISOString(),
          last_reviewed_at: new Date(now).toISOString(),
        };

        set((curr) => ({
          bookmarks: { ...curr.bookmarks, [key]: optimistic },
        }));

        try {
          const updated = await echoApi.reviewBookmark(key, rating);
          set((curr) => ({
            bookmarks: { ...curr.bookmarks, [key]: updated },
          }));
        } catch {
          // Keep optimistic local SRS state if offline
        }
      },

      syncBookmarksFromServer: async () => {
        try {
          const remote = await echoApi.listBookmarks();
          const nextMap: Record<string, BookmarkItem> = {};
          for (const item of remote) {
            nextMap[item.key] = item;
          }
          // The local SQLite database is the source of truth (including deletions
          // merged from other devices), so mirror it exactly instead of unioning.
          set({ bookmarks: nextMap });
        } catch {
          // Ignore offline errors
        }
      },

      recomputeCue: async (cueIndex, opts) => {
        const s = get();
        const cuePos = s.data.cues.findIndex((c) => c.index === cueIndex);
        const cue = cuePos >= 0 ? s.data.cues[cuePos] : s.data.cues[cueIndex];
        if (!cue || s.recomputingCueIdx !== null) return;

        const toastId = `recompute-${cue.index}`;
        set({ recomputingCueIdx: cue.index });
        toast.loading("正在重算本句标注…", { id: toastId });
        try {
          const reqPayload = {
            text: cue.text,
            translation: cue.translation,
            instruction: opts?.instruction ?? null,
            discussion: opts?.discussion ?? [],
            record_feedback: Boolean(opts?.recordFeedback),
          };
          const res = s.sessionId
            ? await echoApi.recomputeSessionCue(s.sessionId, cue.index, reqPayload)
            : await echoApi.recomputeStandaloneCue({
                language: s.data.language,
                cue_index: cue.index,
                cue,
                ...reqPayload,
              });

          const nextCues = s.data.cues.map((c) =>
            c.index === cue.index ? res.cue : c,
          );
          set({
            data: { ...s.data, cues: nextCues },
            selection: defaultSelectionForCue(res.cue),
            recomputingCueIdx: null,
          });
          if (res.provider === "heuristic" || !res.provider) {
            toast.info(
              res.feedback_logged
                ? "已记录切分反馈样本（当前未走外部 AI，本句仅运行本地规则）"
                : "当前未走外部 AI 通道，仅运行了本地分词与句型规则",
              { id: toastId },
            );
          } else {
            toast.success(
              res.feedback_logged
                ? "已按对话结论更新本句缓存，并沉淀至内测规则样本库"
                : `已通过 ${res.provider} 重算本句标注`,
              { id: toastId },
            );
          }
        } catch (err) {
          set({ recomputingCueIdx: null });
          toast.error(err instanceof Error ? err.message : "重算失败", {
            id: toastId,
          });
        }
      },

      applyDiscussionToCue: async (cueIndex, instruction) => {
        const s = get();
        const cue =
          s.data.cues.find((c) => c.index === cueIndex) ?? s.data.cues[cueIndex];
        const sKey = sessionKeyOf(s);
        const rawThread = getThreadForCue(s.threads, sKey, cue);
        const discussion: ChatMessageItem[] = rawThread
          .filter((m) => !m.streaming && m.text.trim().length > 0)
          .slice(-8)
          .map((m) => ({ role: m.role, text: m.text }));

        await get().recomputeCue(cueIndex, {
          instruction: instruction?.trim() || undefined,
          discussion,
          recordFeedback: true,
        });
      },

      updateCueTokens: async (cueIndex, tokens) => {
        await get().directUpdateCue(
          cueIndex,
          { tokens, source_label: "manual_tokens" },
          { successMessage: "已更新假名注音并保存至缓存" },
        );
      },

      directUpdateCue: async (cueIndex, payload, opts) => {
        const s = get();
        const cue =
          s.data.cues.find((c) => c.index === cueIndex) ?? s.data.cues[cueIndex];
        if (!cue) return;

        const undoEntry: CueUndoEntry = {
          sessionId: s.sessionId ?? sessionKeyOf(s),
          cueIndex: cue.index,
          previousCue: cue,
        };

        const optimisticCue: Cue = {
          ...cue,
          ...(payload.text !== undefined && payload.text !== null
            ? { text: payload.text }
            : {}),
          ...(payload.translation !== undefined && payload.translation !== null
            ? { translation: payload.translation }
            : {}),
          ...(payload.tokens !== undefined && payload.tokens !== null
            ? { tokens: payload.tokens }
            : {}),
          ...(payload.phrases !== undefined && payload.phrases !== null
            ? { phrases: payload.phrases }
            : {}),
        };

        const syncSelection = (updatedCue: Cue, currSel: ActiveSelection | null): ActiveSelection | null => {
          if (!currSel || currSel.cueIndex !== updatedCue.index) return currSel;
          if (currSel.kind !== "phrase") return currSel;
          const idx = updatedCue.phrases.findIndex(
            (p) =>
              p.surface === currSel.phrase.surface &&
              p.char_start === currSel.phrase.char_start,
          );
          const fallbackIdx =
            idx >= 0
              ? idx
              : updatedCue.phrases.findIndex(
                  (p) => p.surface === currSel.phrase.surface,
                );
          if (fallbackIdx < 0) return null;
          return {
            kind: "phrase",
            cueIndex: updatedCue.index,
            phraseIndex: fallbackIdx,
            phrase: updatedCue.phrases[fallbackIdx],
          };
        };

        set((curr) => ({
          lastCueUndo: undoEntry,
          data: {
            ...curr.data,
            cues: curr.data.cues.map((c) =>
              c.index === cue.index ? optimisticCue : c,
            ),
          },
          selection: syncSelection(optimisticCue, curr.selection),
        }));

        if (s.sessionId) {
          try {
            const res = await echoApi.patchCueDirect(
              s.sessionId,
              cue.index,
              payload,
            );
            set((curr) => ({
              data: {
                ...curr.data,
                cues: curr.data.cues.map((c) =>
                  c.index === cue.index ? res.cue : c,
                ),
              },
              selection: syncSelection(res.cue, curr.selection),
            }));
            toast.success(opts?.successMessage ?? "已保存修改");
          } catch (err) {
            toast.error(err instanceof Error ? err.message : "保存修改失败");
          }
        } else {
          toast.success(opts?.successMessage ?? "已保存修改");
        }
      },

      proposePatchForCue: async (cueIndex, instruction) => {
        const s = get();
        const cue =
          s.data.cues.find((c) => c.index === cueIndex) ?? s.data.cues[cueIndex];
        if (!cue || s.proposingPatch) return;
        if (!s.sessionId) {
          toast.info("离线/本地未绑定会话，无法生成修改预览");
          return;
        }

        const sKey = sessionKeyOf(s);
        const rawThread = getThreadForCue(s.threads, sKey, cue);
        const discussion: ChatMessageItem[] = rawThread
          .filter((m) => !m.streaming && !m.offlineFallback && m.text.trim().length > 0)
          .slice(-8)
          .map((m) => ({ role: m.role, text: m.text }));

        set({ proposingPatch: true });
        try {
          const res = await echoApi.proposeCuePatch(s.sessionId, cue.index, {
            discussion,
            instruction: instruction?.trim() || undefined,
          });
          if (!res.ops || res.ops.length === 0) {
            set({ proposingPatch: false, pendingPatch: null });
            toast.info("未检测到需要修改的读音、短语或译文");
            return;
          }
          set({
            proposingPatch: false,
            pendingPatch: {
              sessionKey: sKey,
              cueIndex: cue.index,
              ops: res.ops,
              selectedIds: res.ops.map((op) => op.op_id),
              provider: res.provider,
            },
          });
        } catch (err) {
          set({ proposingPatch: false });
          toast.error(err instanceof Error ? err.message : "分析修改建议失败");
        }
      },

      togglePatchOp: (opId) => {
        set((curr) => {
          if (!curr.pendingPatch) return curr;
          const exists = curr.pendingPatch.selectedIds.includes(opId);
          const selectedIds = exists
            ? curr.pendingPatch.selectedIds.filter((id) => id !== opId)
            : [...curr.pendingPatch.selectedIds, opId];
          return {
            pendingPatch: {
              ...curr.pendingPatch,
              selectedIds,
            },
          };
        });
      },

      dismissPendingPatch: () => set({ pendingPatch: null }),

      applySelectedPatchOps: async (cueIndex, selectedOps) => {
        const s = get();
        const cue =
          s.data.cues.find((c) => c.index === cueIndex) ?? s.data.cues[cueIndex];
        if (!cue || selectedOps.length === 0) return;

        // 1. Apply selected token_span ops
        let nextTokens: RubyToken[] = [...cue.tokens];
        const tokenOps = selectedOps
          .filter(
            (op) =>
              op.kind === "token_span" &&
              op.char_start != null &&
              op.char_end != null &&
              Array.isArray(op.replacement_tokens) &&
              op.replacement_tokens.length > 0,
          )
          .sort((a, b) => (a.char_start ?? 0) - (b.char_start ?? 0));

        if (tokenOps.length > 0) {
          let cur = 0;
          const positioned = cue.tokens.map((tok) => {
            const start = cur;
            const end = cur + tok.surface.length;
            cur = end;
            return { start, end, tok };
          });
          const rebuilt: RubyToken[] = [];
          let opIdx = 0;
          let i = 0;
          while (i < positioned.length) {
            const item = positioned[i];
            while (
              opIdx < tokenOps.length &&
              (tokenOps[opIdx].char_end ?? 0) <= item.start
            ) {
              opIdx += 1;
            }
            const op = tokenOps[opIdx];
            if (!op || (op.char_start ?? 0) >= item.end) {
              rebuilt.push(item.tok);
              i += 1;
              continue;
            }
            const opStart = op.char_start ?? 0;
            const opEnd = op.char_end ?? 0;
            if (item.start < opStart) {
              const prefix = item.tok.surface.slice(0, opStart - item.start);
              if (prefix) {
                rebuilt.push({
                  surface: prefix,
                  reading: hasKanjiText(prefix) ? item.tok.reading : "",
                });
              }
            }
            for (const rt of op.replacement_tokens ?? []) {
              rebuilt.push({ surface: rt.surface, reading: rt.reading ?? "" });
            }
            while (i < positioned.length && positioned[i].end <= opEnd) {
              i += 1;
            }
            if (i < positioned.length && positioned[i].start < opEnd) {
              const tail = positioned[i];
              const suffix = tail.tok.surface.slice(opEnd - tail.start);
              if (suffix) {
                rebuilt.push({
                  surface: suffix,
                  reading: hasKanjiText(suffix) ? tail.tok.reading : "",
                });
              }
              i += 1;
            }
            opIdx += 1;
          }
          nextTokens = rebuilt.filter((t) => t.surface.length > 0);
        }

        // 2. Apply selected phrase_remove & phrase_upsert ops
        let nextPhrases: PhraseChunk[] = [...cue.phrases];
        const removeOps = selectedOps.filter((op) => op.kind === "phrase_remove");
        if (removeOps.length > 0) {
          const surfacesToRemove = new Set(
            removeOps
              .map((op) => op.remove_surface?.trim())
              .filter((v): v is string => Boolean(v)),
          );
          nextPhrases = nextPhrases.filter(
            (p) => !surfacesToRemove.has(p.surface.trim()),
          );
        }
        const upsertOps = selectedOps.filter(
          (op) => op.kind === "phrase_upsert" && op.phrase,
        );
        for (const op of upsertOps) {
          const incoming = op.phrase!;
          nextPhrases = nextPhrases.filter((existing) => {
            if (existing.surface === incoming.surface) return false;
            const overlaps =
              existing.char_start < incoming.char_end &&
              incoming.char_start < existing.char_end;
            return !overlaps;
          });
          nextPhrases.push(incoming);
        }
        if (removeOps.length > 0 || upsertOps.length > 0) {
          nextPhrases.sort((a, b) => a.char_start - b.char_start);
        }

        // 3. Apply selected translation op
        const transOp = [...selectedOps]
          .reverse()
          .find((op) => op.kind === "translation" && op.translation != null);
        const nextTranslation = transOp
          ? (transOp.translation ?? "")
          : cue.translation;

        set({ pendingPatch: null });
        await get().directUpdateCue(
          cue.index,
          {
            translation: nextTranslation,
            tokens: nextTokens,
            phrases: nextPhrases,
            source_label: "surgical_patch",
          },
          { successMessage: "已应用所选修改" },
        );
      },

      undoLastCueEdit: async () => {
        const s = get();
        const undo = s.lastCueUndo;
        if (!undo) return;
        const prevCue = undo.previousCue;

        set((curr) => ({
          lastCueUndo: null,
          data: {
            ...curr.data,
            cues: curr.data.cues.map((c) =>
              c.index === prevCue.index ? prevCue : c,
            ),
          },
          selection:
            curr.selection?.cueIndex === prevCue.index
              ? defaultSelectionForCue(prevCue)
              : curr.selection,
        }));

        if (s.sessionId && undo.sessionId === s.sessionId) {
          try {
            const res = await echoApi.patchCueDirect(
              s.sessionId,
              prevCue.index,
              {
                text: prevCue.text,
                translation: prevCue.translation,
                tokens: prevCue.tokens,
                phrases: prevCue.phrases,
                source_label: "undo",
              },
            );
            set((curr) => ({
              data: {
                ...curr.data,
                cues: curr.data.cues.map((c) =>
                  c.index === prevCue.index ? res.cue : c,
                ),
              },
            }));
          } catch (err) {
            toast.error(err instanceof Error ? err.message : "撤回同步失败");
            return;
          }
        }
        toast.success("已撤回刚才的修改");
      },

      clearCueDiscussion: (cueIndex) => {
        const s = get();
        const cue =
          s.data.cues.find((c) => c.index === cueIndex) ?? s.data.cues[cueIndex];
        if (!cue) return;
        const sKey = sessionKeyOf(s);
        const nextThreads = { ...s.threads };
        if (cue.line_hash) {
          delete nextThreads[`${sKey}:${cue.line_hash}`];
        }
        delete nextThreads[`${sKey}:${cue.index}`];

        const shouldClearPatch =
          s.pendingPatch !== null &&
          s.pendingPatch.sessionKey === sKey &&
          s.pendingPatch.cueIndex === cue.index;

        set({
          threads: nextThreads,
          ...(shouldClearPatch ? { pendingPatch: null } : {}),
        });

        if (s.sessionId) {
          void echoApi
            .deleteCueDiscussion(
              s.sessionId,
              cue.line_hash || "",
              cue.text,
              s.data.language,
            )
            .catch(() => {
              // Ignore offline errors
            });
        }
      },

      enrichCurrentSession: async () => {
        const s = get();
        if (!s.sessionId || s.enriching) return;
        set({ enriching: true });
        try {
          const res = await echoApi.enrichSession(s.sessionId);
          const activeIdx = Math.max(
            0,
            cueIndexAt(res.data.cues, get().currentTime),
          );
          const totalPhrases = res.data.cues.reduce(
            (acc, c) => acc + (c.phrases?.length ?? 0),
            0,
          );
          const usedAI = res.provider && res.provider !== "heuristic";
          set({
            data: res.data,
            enriched: Boolean(usedAI && totalPhrases > 0),
            enriching: false,
            cachePath: res.cache_path ?? s.cachePath,
            selection: defaultSelectionForCue(res.data.cues[activeIdx]),
          });
          if (!usedAI) {
            toast.info(
              `外部 AI 通道未响应，仅执行本地规则匹配（共标出 ${totalPhrases} 处固定句型）`,
            );
          } else {
            toast.success(
              `已通过 ${res.provider} 完成校准（共提取 ${totalPhrases} 处短语块）`,
            );
          }
        } catch (err) {
          set({ enriching: false });
          toast.error(err instanceof Error ? err.message : "批量校准失败");
        }
      },

      translateCurrentSession: async () => {
        const s = get();
        if (!s.sessionId || s.translating) return;
        set({ translating: true });
        try {
          const res = await echoApi.translateSession(s.sessionId);
          set({
            data: res.data,
            translating: false,
            cachePath: res.cache_path ?? s.cachePath,
          });
          if (res.translated_cues > 0) {
            toast.success(
              `已通过 ${res.provider} 补齐 ${res.translated_cues} 句中文译文并写入缓存`,
            );
          } else {
            toast.info("当前外部 AI 通道未返回译文，请检查设置中的模型通道");
          }
        } catch (err) {
          set({ translating: false });
          toast.error(err instanceof Error ? err.message : "批量补齐译文失败");
        }
      },

      setAiDraft: (aiDraft) => set({ aiDraft }),

      setAiWebSearchMode: (aiWebSearchMode) => set({ aiWebSearchMode }),

      prefillAskInput: (surface) => {
        const s = get();
        const targetPrefix = surface ? `追问「${surface}」：` : "追问这一句：";
        let nextDraft = targetPrefix;
        const curr = s.aiDraft;
        if (curr.trim() && !PREFILL_ONLY_RE.test(curr)) {
          if (surface && !curr.includes(`「${surface}」`)) {
            nextDraft = `${curr}「${surface}」`;
          } else {
            nextDraft = curr;
          }
        }
        set({
          aiOpen: true,
          aiDraft: nextDraft,
          aiFocusNonce: s.aiFocusNonce + 1,
        });
      },

      askAI: async (question) => {
        const trimmed = question.trim();
        if (!trimmed) return;
        const s = get();
        if (s.aiStreamingThreadKey) return;

        const cues = s.data.cues;
        const pos = Math.max(0, cueIndexAt(cues, s.currentTime));
        const cue = cues[pos];
        if (!cue) return;

        const sKey = sessionKeyOf(s);
        const threadKey = cueDiscussionId(sKey, cue);
        const existingThread = getThreadForCue(s.threads, sKey, cue);

        const history: ChatMessageItem[] = existingThread
          .filter((m) => m.text.trim().length > 0)
          .slice(-8)
          .map((m) => ({ role: m.role, text: m.text }));

        let selectionSurface: string | null = null;
        let selectionMeaning: string | null = null;
        if (s.selection?.cueIndex === cue.index) {
          if (s.selection.kind === "phrase") {
            selectionSurface = s.selection.phrase.surface;
            selectionMeaning = s.selection.phrase.meaning_zh;
          } else {
            selectionSurface = s.selection.surface;
            const wKey = wordCacheKey(
              sKey,
              cue.index,
              s.selection.surface,
              s.selection.charStart,
            );
            const cachedWord = s.wordCache[wKey];
            selectionMeaning =
              cachedWord?.context_meaning_zh ??
              cachedWord?.dict_meanings[0] ??
              null;
          }
        }

        const winStart = Math.max(0, pos - 3);
        const winEnd = Math.min(cues.length, pos + 4);
        const cuesWindow = cues.slice(winStart, winEnd);

        msgCounter += 1;
        const userMsg: UIChatMessage = {
          id: `msg-${msgCounter}-u`,
          role: "user",
          text: trimmed,
        };
        const aiMsgId = `msg-${msgCounter}-a`;
        const aiMsg: UIChatMessage = {
          id: aiMsgId,
          role: "ai",
          text: "",
          streaming: true,
        };

        set({
          aiOpen: true,
          aiDraft: "",
          aiStreamingThreadKey: threadKey,
          threads: {
            ...s.threads,
            [threadKey]: [...existingThread, userMsg, aiMsg],
          },
        });

        echoApi.postStudyEvent({
          event_type: "ai_ask",
          session_id: s.sessionId,
          language: s.data.language,
          surface: selectionSurface,
          cue_text: cue.text,
          payload: { question: trimmed },
        });

        activeAskAbort?.abort();
        const controller = new AbortController();
        activeAskAbort = controller;

        const appendDelta = (delta: string, offline = false) => {
          set((curr) => {
            const list = curr.threads[threadKey] ?? [];
            return {
              threads: {
                ...curr.threads,
                [threadKey]: list.map((m) =>
                  m.id === aiMsgId
                    ? {
                        ...m,
                        text: m.text + delta,
                        offlineFallback: offline || m.offlineFallback,
                      }
                    : m,
                ),
              },
            };
          });
        };

        try {
          await echoApi.streamAskAI(
            {
              session_id: s.sessionId,
              language: s.data.language,
              cue_index: cue.index,
              cues_window: cuesWindow,
              question: trimmed,
              selection_surface: selectionSurface,
              selection_meaning: selectionMeaning,
              history,
              web_search: s.aiWebSearchMode,
            },
            (delta) => appendDelta(delta, false),
            controller.signal,
            (evt: WebSearchEvent) => {
              set((curr) => {
                const list = curr.threads[threadKey] ?? [];
                return {
                  threads: {
                    ...curr.threads,
                    [threadKey]: list.map((m) =>
                      m.id === aiMsgId ? { ...m, search: evt } : m,
                    ),
                  },
                };
              });
            },
          );
        } catch {
          appendDelta("本地后端未连接，请确认后端服务已启动。", true);
        } finally {
          set((curr) => {
            const list = curr.threads[threadKey] ?? [];
            return {
              aiStreamingThreadKey:
                curr.aiStreamingThreadKey === threadKey
                  ? null
                  : curr.aiStreamingThreadKey,
              threads: {
                ...curr.threads,
                [threadKey]: list.map((m) =>
                  m.id === aiMsgId ? { ...m, streaming: false } : m,
                ),
              },
            };
          });

          const finalizedList = get().threads[threadKey] ?? [];
          const messagesToSave: ChatMessageItem[] = finalizedList
            .filter(
              (m) =>
                !m.streaming &&
                !m.offlineFallback &&
                m.text.trim().length > 0,
            )
            .map((m) => ({ role: m.role, text: m.text }));

          if (s.sessionId && messagesToSave.length > 0) {
            void echoApi
              .saveCueDiscussion({
                session_id: s.sessionId,
                language: s.data.language,
                line_hash: cue.line_hash || "",
                cue_text: cue.text,
                messages: messagesToSave,
              })
              .then((res) => {
                if (res.line_hash && !cue.line_hash) {
                  set((curr) => {
                    if (curr.sessionId !== s.sessionId) return curr;
                    const oldKey = `${sKey}:${cue.index}`;
                    const newKey = `${sKey}:${res.line_hash}`;
                    const nextThreads = { ...curr.threads };
                    if (nextThreads[oldKey]) {
                      nextThreads[newKey] = nextThreads[oldKey];
                      delete nextThreads[oldKey];
                    }
                    return {
                      data: {
                        ...curr.data,
                        cues: curr.data.cues.map((c) =>
                          c.index === cue.index
                            ? { ...c, line_hash: res.line_hash }
                            : c,
                        ),
                      },
                      threads: nextThreads,
                    };
                  });
                }
              })
              .catch(() => {
                // Ignore offline errors when persisting discussion
              });
          }
        }
      },

      setOpen: (key, v) => set({ [key]: v } as Pick<SessionState, typeof key>),

      openSourceDialog: (tab = "library") =>
        set({ sourceOpen: true, sourceTab: tab }),
    }),
    {
      name: "echo-workbench-prefs-v2",
      storage: createJSONStorage(() => localStorage),
      partialize: (s) => ({
        bookmarks: s.bookmarks,
        furigana: s.furigana,
        showTranslation: s.showTranslation,
        lastSessionId: s.lastSessionId,
        positions: s.positions,
      }),
      merge: (persisted, current) => {
        const p = (persisted ?? {}) as Partial<
          Pick<
            SessionState,
            | "bookmarks"
            | "furigana"
            | "showTranslation"
            | "lastSessionId"
            | "positions"
          >
        >;
        return {
          ...current,
          bookmarks: p.bookmarks ?? current.bookmarks,
          theme: "light",
          furigana: p.furigana ?? true,
          showTranslation: p.showTranslation ?? true,
          lastSessionId: p.lastSessionId ?? null,
          positions: p.positions ?? {},
          autoPause: false,
        };
      },
    },
  ),
);
