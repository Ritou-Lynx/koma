import type {
  ActiveStudyContextResponse,
  AlignSubtitleRequest,
  AlignSubtitleResponse,
  AppSettingsPayload,
  AppSettingsResponse,
  ArticleSummary,
  AskAIRequest,
  BatchUrlSourceRequest,
  BookmarkItem,
  BrowseDirsResponse,
  CanonicalFormResponse,
  ChatMessageItem,
  CreateArticleRequest,
  Cue,
  CueDiscussionsResponse,
  DeleteSessionResponse,
  DirectUpdateCueRequest,
  EnrichSessionResponse,
  FlashcardRating,
  GitHubSyncStatus,
  GitHubSyncTestResult,
  McpPairingStatus,
  GrammarClusterDetail,
  GrammarClusterSummary,
  GrammarPracticeResponse,
  HealthResponse,
  KnowledgeNoteItem,
  Language,
  LoadSessionRequest,
  MediaRootInspection,
  ProposeCuePatchResponse,
  RecomputeCueRequest,
  RecomputeCueResponse,
  SaveCueDiscussionRequest,
  SaveCueDiscussionResponse,
  SaveKnowledgeNoteRequest,
  SessionDetailResponse,
  SessionsListResponse,
  StudyEventRequest,
  StudySummaryResponse,
  SubtitleTrackInfo,
  TestChannelResponse,
  TranscribeRequest,
  TranscribeResponse,
  TranslateSessionResponse,
  UpdateGrammarProgressRequest,
  UpsertBookmarkRequest,
  UpsertBookmarkResponse,
  UrlProbeResponse,
  UrlSourceRequest,
  WebSearchEvent,
  WordLookupRequest,
  WordLookupResponse,
} from "@/types/echo";

export class ApiError extends Error {
  status: number;
  constructor(message: string, status = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function parseError(res: Response): Promise<string> {
  try {
    const data = (await res.json()) as { detail?: unknown; message?: string };
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail)) {
      return data.detail
        .map((d) => (typeof d === "object" && d && "msg" in d ? String(d.msg) : String(d)))
        .join("; ");
    }
    if (typeof data.message === "string") return data.message;
  } catch {
    // ignore JSON parse errors
  }
  return `请求失败 (${res.status})`;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, {
      ...init,
      headers: {
        ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError("本地后端未连接 (127.0.0.1:8000)", 0);
  }
  if (!res.ok) {
    throw new ApiError(await parseError(res), res.status);
  }
  return (await res.json()) as T;
}

export const echoApi = {
  getHealth(): Promise<HealthResponse> {
    return requestJson<HealthResponse>("/api/health");
  },

  listSessions(): Promise<SessionsListResponse> {
    return requestJson<SessionsListResponse>("/api/sessions");
  },

  async getSession(sessionId: string): Promise<SessionDetailResponse> {
    return requestJson<SessionDetailResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}`,
    );
  },

  deleteSession(
    sessionId: string,
    scope: "single" | "collection" = "single",
  ): Promise<DeleteSessionResponse> {
    return requestJson<DeleteSessionResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}?scope=${scope}`,
      { method: "DELETE" },
    );
  },

  loadSession(payload: LoadSessionRequest): Promise<SessionDetailResponse> {
    return requestJson<SessionDetailResponse>("/api/sessions/load", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  uploadSession(params: {
    video: File;
    subtitle?: File | null;
    language?: Language | null;
  }): Promise<SessionDetailResponse> {
    const fd = new FormData();
    fd.append("video", params.video);
    // Provide alias field "file" only if backend reads "video"; FastAPI UploadFile matches field name "video"
    if (params.subtitle) {
      fd.append("subtitle", params.subtitle);
    }
    if (params.language) {
      fd.append("language", params.language);
    }
    return requestJson<SessionDetailResponse>("/api/sessions/upload", {
      method: "POST",
      body: fd,
    });
  },

  probeUrlSource(url: string): Promise<UrlProbeResponse> {
    return requestJson<UrlProbeResponse>("/api/sources/url/probe", {
      method: "POST",
      body: JSON.stringify({ url }),
    });
  },

  loadUrlSource(payload: UrlSourceRequest): Promise<SessionDetailResponse> {
    return requestJson<SessionDetailResponse>("/api/sources/url", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  loadUrlBatch(payload: BatchUrlSourceRequest): Promise<SessionDetailResponse> {
    return requestJson<SessionDetailResponse>("/api/sources/url/batch", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  enrichSession(sessionId: string): Promise<EnrichSessionResponse> {
    return requestJson<EnrichSessionResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/enrich`,
      { method: "POST" },
    );
  },

  translateSession(sessionId: string): Promise<TranslateSessionResponse> {
    return requestJson<TranslateSessionResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/translate`,
      { method: "POST" },
    );
  },

  async getSubtitleTracks(params: {
    session_id?: string | null;
    video_path?: string | null;
  }): Promise<SubtitleTrackInfo[]> {
    const qs = new URLSearchParams();
    if (params.session_id) qs.set("session_id", params.session_id);
    if (params.video_path) qs.set("video_path", params.video_path);
    const raw = await requestJson<
      SubtitleTrackInfo[] | { tracks?: SubtitleTrackInfo[] }
    >(`/api/sources/tracks?${qs.toString()}`);
    if (Array.isArray(raw)) return raw;
    return raw.tracks ?? [];
  },

  uploadSubtitle(params: {
    file: File;
    session_id?: string | null;
    video_path?: string | null;
    language?: Language | null;
    auto_align?: boolean;
    manual_offset_ms?: number | null;
  }): Promise<
    Partial<AlignSubtitleResponse> & {
      subtitle_path?: string;
      path?: string;
      session_id?: string;
    }
  > {
    const fd = new FormData();
    fd.append("file", params.file);
    if (params.session_id) fd.append("session_id", params.session_id);
    if (params.video_path) fd.append("video_path", params.video_path);
    if (params.language) fd.append("language", params.language);
    if (params.auto_align !== undefined) {
      fd.append("auto_align", String(params.auto_align));
    }
    if (params.manual_offset_ms !== undefined && params.manual_offset_ms !== null) {
      fd.append("manual_offset_ms", String(params.manual_offset_ms));
    }
    return requestJson("/api/subtitles/upload", {
      method: "POST",
      body: fd,
    });
  },

  alignSubtitle(payload: AlignSubtitleRequest): Promise<AlignSubtitleResponse> {
    return requestJson<AlignSubtitleResponse>("/api/subtitles/align", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  transcribeSubtitle(payload: TranscribeRequest): Promise<TranscribeResponse> {
    return requestJson<TranscribeResponse>("/api/subtitles/transcribe", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getTranscribeProgress(): Promise<{
    active: boolean;
    progress: number;
    cues: number;
    detail: string;
  }> {
    return requestJson("/api/subtitles/transcribe/progress");
  },

  lookupWord(payload: WordLookupRequest): Promise<WordLookupResponse> {
    return requestJson<WordLookupResponse>("/api/lookup/word", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getCanonicalForm(
    surface: string,
    lang: Language,
    note?: string,
  ): Promise<CanonicalFormResponse> {
    return requestJson<CanonicalFormResponse>(
      `/api/lookup/canonical?surface=${encodeURIComponent(surface)}&lang=${lang}&note=${encodeURIComponent(note || "")}`,
    );
  },

  recomputeSessionCue(
    sessionId: string,
    cueIndex: number,
    payload: RecomputeCueRequest,
  ): Promise<RecomputeCueResponse> {
    return requestJson<RecomputeCueResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/cues/${cueIndex}/recompute`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  recomputeStandaloneCue(
    payload: RecomputeCueRequest & {
      language: Language;
      cue_index?: number;
      cue?: Cue;
    },
  ): Promise<RecomputeCueResponse> {
    return requestJson<RecomputeCueResponse>("/api/ai/recompute-cue", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  proposeCuePatch(
    sessionId: string,
    cueIndex: number,
    payload: { discussion: ChatMessageItem[]; instruction?: string },
  ): Promise<ProposeCuePatchResponse> {
    return requestJson<ProposeCuePatchResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/cues/${cueIndex}/propose-patch`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  patchCueDirect(
    sessionId: string,
    cueIndex: number,
    payload: DirectUpdateCueRequest,
  ): Promise<RecomputeCueResponse> {
    return requestJson<RecomputeCueResponse>(
      `/api/sessions/${encodeURIComponent(sessionId)}/cues/${cueIndex}`,
      {
        method: "PATCH",
        body: JSON.stringify(payload),
      },
    );
  },

  getCueDiscussions(sessionId: string): Promise<CueDiscussionsResponse> {
    return requestJson<CueDiscussionsResponse>(
      `/api/study/discussions?session_id=${encodeURIComponent(sessionId)}`,
    );
  },

  saveCueDiscussion(
    payload: SaveCueDiscussionRequest,
  ): Promise<SaveCueDiscussionResponse> {
    return requestJson<SaveCueDiscussionResponse>("/api/study/discussions", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  deleteCueDiscussion(
    sessionId: string,
    lineHash: string,
    cueText: string,
    language: Language,
  ): Promise<{ ok: boolean }> {
    const qs = new URLSearchParams({
      session_id: sessionId,
      line_hash: lineHash,
      cue_text: cueText,
      language,
    });
    return requestJson<{ ok: boolean }>(`/api/study/discussions?${qs.toString()}`, {
      method: "DELETE",
    });
  },

  async streamAskAI(
    payload: AskAIRequest,
    onDelta: (delta: string) => void,
    signal?: AbortSignal,
    onSearch?: (event: WebSearchEvent) => void,
  ): Promise<void> {
    let res: Response;
    try {
      res = await fetch("/api/ai/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
        signal,
      });
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      throw new ApiError("本地后端未连接", 0);
    }

    if (!res.ok) {
      throw new ApiError(await parseError(res), res.status);
    }

    const contentType = res.headers.get("content-type") ?? "";
    if (contentType.includes("application/json") || !res.body) {
      const data = (await res.json()) as {
        answer?: string;
        text?: string;
        delta?: string;
      };
      const text = data.answer ?? data.text ?? data.delta ?? "";
      if (text) onDelta(text);
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    const handleLine = (rawLine: string): boolean => {
      const line = rawLine.trim();
      if (!line || line.startsWith(":")) return false;
      if (!line.startsWith("data:")) return false;
      const body = line.slice(5).trim();
      if (!body || body === "[DONE]") return body === "[DONE]";
      try {
        const parsed = JSON.parse(body) as {
          delta?: string;
          text?: string;
          content?: string;
          error?: string;
          done?: boolean;
          search?: WebSearchEvent;
        };
        if (parsed.error) {
          onDelta(`\n[错误：${parsed.error}]`);
          return true;
        }
        if (parsed.search && onSearch) {
          onSearch(parsed.search);
        }
        const chunk = parsed.delta ?? parsed.text ?? parsed.content ?? "";
        if (chunk) onDelta(chunk);
        if (parsed.done) return true;
      } catch {
        // Plain text SSE data payload fallback
        onDelta(body);
      }
      return false;
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? "";
      for (const l of lines) {
        if (handleLine(l)) return;
      }
    }
    if (buffer.trim()) {
      handleLine(buffer);
    }
  },

  postStudyEvent(payload: StudyEventRequest): void {
    void fetch("/api/study/events", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }).catch(() => {
      // Silently ignore offline errors for background telemetry/bookmarks
    });
  },

  listBookmarks(): Promise<BookmarkItem[]> {
    return requestJson<BookmarkItem[]>("/api/study/bookmarks");
  },

  upsertBookmark(
    payload: UpsertBookmarkRequest,
  ): Promise<UpsertBookmarkResponse> {
    return requestJson<UpsertBookmarkResponse>("/api/study/bookmarks", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  removeBookmark(key: string): Promise<{ ok: boolean; bookmarks: BookmarkItem[] }> {
    return requestJson<{ ok: boolean; bookmarks: BookmarkItem[] }>(
      `/api/study/bookmarks?key=${encodeURIComponent(key)}`,
      { method: "DELETE" },
    );
  },

  reviewBookmark(key: string, rating: FlashcardRating): Promise<BookmarkItem> {
    return requestJson<BookmarkItem>("/api/study/bookmarks/review", {
      method: "POST",
      body: JSON.stringify({ key, rating }),
    });
  },

  getStudySummary(date?: string): Promise<StudySummaryResponse> {
    const qs = date ? `?date=${encodeURIComponent(date)}` : "";
    return requestJson<StudySummaryResponse>(`/api/study/summary${qs}`);
  },

  async listKnowledgeNotes(language?: Language): Promise<KnowledgeNoteItem[]> {
    const list = await requestJson<KnowledgeNoteItem[]>("/api/study/notes");
    return language ? list.filter((n) => n.language === language) : list;
  },

  saveKnowledgeNote(payload: SaveKnowledgeNoteRequest): Promise<KnowledgeNoteItem> {
    return requestJson<KnowledgeNoteItem>("/api/study/notes", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  deleteKnowledgeNote(noteId: string): Promise<{ ok: boolean }> {
    return requestJson<{ ok: boolean }>(
      `/api/study/notes/${encodeURIComponent(noteId)}`,
      { method: "DELETE" },
    );
  },

  syncImcp(date?: string): Promise<{ ok: boolean; synced_to: string }> {
    const qs = date ? `?date=${encodeURIComponent(date)}` : "";
    return requestJson<{ ok: boolean; synced_to: string }>(
      `/api/study/sync-imcp${qs}`,
      { method: "POST" },
    );
  },

  getActiveStudyContext(): Promise<ActiveStudyContextResponse> {
    return requestJson<ActiveStudyContextResponse>("/api/study/active-context");
  },

  listArticles(): Promise<ArticleSummary[]> {
    return requestJson<ArticleSummary[]>("/api/articles");
  },

  createArticle(payload: CreateArticleRequest): Promise<SessionDetailResponse> {
    return requestJson<SessionDetailResponse>("/api/articles", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  curateArticles(count = 1): Promise<ArticleSummary[]> {
    return requestJson<ArticleSummary[]>("/api/articles/curate", {
      method: "POST",
      body: JSON.stringify({ count }),
    });
  },

  listGrammarClusters(params?: {
    q?: string;
    level?: string;
  }): Promise<GrammarClusterSummary[]> {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.level) qs.set("level", params.level);
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return requestJson<GrammarClusterSummary[]>(
      `/api/grammar/clusters${suffix}`,
    );
  },

  getGrammarCluster(clusterId: string): Promise<GrammarClusterDetail> {
    return requestJson<GrammarClusterDetail>(
      `/api/grammar/clusters/${encodeURIComponent(clusterId)}`,
    );
  },

  updateGrammarProgress(
    clusterId: string,
    payload: UpdateGrammarProgressRequest,
  ): Promise<GrammarClusterDetail> {
    return requestJson<GrammarClusterDetail>(
      `/api/grammar/clusters/${encodeURIComponent(clusterId)}/progress`,
      {
        method: "PUT",
        body: JSON.stringify(payload),
      },
    );
  },

  generateGrammarPractice(
    clusterId: string,
    payload: {
      weak_sub_items?: string[];
      focus_instruction?: string;
      count?: number;
    },
  ): Promise<GrammarPracticeResponse> {
    return requestJson<GrammarPracticeResponse>(
      `/api/grammar/clusters/${encodeURIComponent(clusterId)}/practice`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    );
  },

  getSettings(): Promise<AppSettingsResponse> {
    return requestJson<AppSettingsResponse>("/api/settings");
  },

  updateSettings(payload: AppSettingsPayload): Promise<AppSettingsResponse> {
    return requestJson<AppSettingsResponse>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  inspectMediaRoot(path: string): Promise<MediaRootInspection> {
    return requestJson<MediaRootInspection>(
      `/api/settings/media-root/inspect?path=${encodeURIComponent(path)}`,
    );
  },

  browseDirs(path = ""): Promise<BrowseDirsResponse> {
    return requestJson<BrowseDirsResponse>(
      `/api/settings/browse?path=${encodeURIComponent(path)}`,
    );
  },

  testAiChannel(provider?: string): Promise<TestChannelResponse> {
    return requestJson<TestChannelResponse>("/api/settings/test-ai", {
      method: "POST",
      body: JSON.stringify({ provider: provider ?? null }),
    });
  },

  openCliTerminal(
    provider: string,
  ): Promise<{ ok: boolean; command: string }> {
    return requestJson<{ ok: boolean; command: string }>(
      "/api/settings/open-cli-terminal",
      {
        method: "POST",
        body: JSON.stringify({ provider }),
      },
    );
  },

  getGitHubSyncStatus(): Promise<GitHubSyncStatus> {
    return requestJson<GitHubSyncStatus>("/api/sync/github/status");
  },

  testGitHubSync(): Promise<GitHubSyncTestResult> {
    return requestJson<GitHubSyncTestResult>("/api/sync/github/test", {
      method: "POST",
    });
  },

  runGitHubSync(): Promise<GitHubSyncStatus> {
    return requestJson<GitHubSyncStatus>("/api/sync/github/run", {
      method: "POST",
    });
  },

  // Channel-generic sync (active channel: GitHub fallback or the i MCP hub).
  getSyncStatus(): Promise<GitHubSyncStatus> {
    return requestJson<GitHubSyncStatus>("/api/sync/status");
  },

  testSync(): Promise<GitHubSyncTestResult> {
    return requestJson<GitHubSyncTestResult>("/api/sync/test", { method: "POST" });
  },

  runSync(): Promise<GitHubSyncStatus> {
    return requestJson<GitHubSyncStatus>("/api/sync/run", { method: "POST" });
  },

  // MCP hub loopback OAuth pairing.
  startMcpPairing(mcpUrl?: string): Promise<McpPairingStatus> {
    return requestJson<McpPairingStatus>("/api/sync/mcp/pair", {
      method: "POST",
      body: JSON.stringify({ mcp_url: mcpUrl ?? "" }),
    });
  },

  getMcpPairingStatus(): Promise<McpPairingStatus> {
    return requestJson<McpPairingStatus>("/api/sync/mcp/pair/status");
  },

  unpairMcp(): Promise<{ ok: boolean; paired: boolean }> {
    return requestJson<{ ok: boolean; paired: boolean }>("/api/sync/mcp/unpair", {
      method: "POST",
    });
  },
};
