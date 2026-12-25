import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { echoApi } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import type {
  AppSettingsPayload,
  AppSettingsResponse,
  BrowseDirsResponse,
  GitHubSyncResult,
  GitHubSyncStatus,
  GitHubSyncTestResult,
  McpPairingStatus,
  MediaRootInspection,
} from "@/types/echo";
import {
  Check,
  ChevronDown,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  Cloud,
  Copy,
  Folder,
  FolderOpen,
  Loader2,
  Play,
  RefreshCw,
  Smartphone,
  Terminal,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

const PROVIDERS = [
  { value: "codex", label: "Codex CLI", isCli: true },
  { value: "claude", label: "Claude CLI", isCli: true },
  { value: "agy", label: "AGY CLI", isCli: true },
  { value: "opencode", label: "OpenCode CLI", isCli: true },
  { value: "openai_compat", label: "OpenAI 兼容接口", isCli: false },
] as const;

const TOOL_SPECS: Array<{ key: string; label: string; tip: string }> = [
  {
    key: "sudachipy",
    label: "SudachiPy",
    tip: "日语分词与词根原形分析（已内置安装）",
  },
  {
    key: "ffmpeg",
    label: "FFmpeg",
    tip: "可选：仅在播放部分 MKV 无声或提取视频内封字幕时需要",
  },
  {
    key: "ffsubsync",
    label: "ffsubsync",
    tip: "可选：导入外挂字幕时按人声自动对齐时间轴",
  },
  {
    key: "faster_whisper",
    label: "Whisper",
    tip: "可选：用于无字幕生肉视频的本地语音转写",
  },
  {
    key: "bbdown",
    label: "BBDown",
    tip: "可选：B 站高画质与番剧多 P 增强归档工具（未安装时走内置轻量解析）",
  },
  {
    key: "yt_dlp",
    label: "yt-dlp",
    tip: "可选：YouTube 播放列表与离线视频下载（未安装时走在线嵌入播放）",
  },
];

const INPUT_CLS =
  "h-9 w-full rounded-md border bg-background px-3 text-xs text-foreground placeholder:text-muted-foreground/55 focus:border-ring/70 focus:outline-none";

const SELECT_CLS =
  "h-9 w-full rounded-md border bg-background px-2.5 text-xs text-foreground focus:border-ring/70 focus:outline-none";

function formatSyncTime(iso: string): string {
  if (!iso) return "尚未同步";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString();
}

function summarizeSyncResult(r?: GitHubSyncResult | null): string {
  if (!r) return "";
  if (r.error) return "失败";
  const merged =
    (r.bookmarks_added ?? 0) +
    (r.bookmarks_updated ?? 0) +
    (r.bookmarks_deleted ?? 0) +
    (r.notes_added ?? 0) +
    (r.notes_updated ?? 0) +
    (r.notes_deleted ?? 0) +
    (r.grammar_updated ?? 0);
  const parts: string[] = [r.pushed ? "已上传本机改动" : "本机无新改动"];
  if (merged > 0) parts.push(`合并 ${merged} 项`);
  if (r.remote_devices) parts.push(`其他设备 ${r.remote_devices} 台`);
  return parts.join(" · ");
}

function FieldLabel({ label, tip }: { label: string; tip?: string }) {
  return (
    <div className="flex items-center gap-1 text-xs text-muted-foreground">
      <span>{label}</span>
      {tip && (
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              tabIndex={-1}
              className="inline-flex text-muted-foreground/65 transition-smooth hover:text-foreground"
              aria-label={tip}
            >
              <CircleAlert className="size-3.5" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="top" className="max-w-60 text-xs">
            {tip}
          </TooltipContent>
        </Tooltip>
      )}
    </div>
  );
}

function SettingsBody({ onClose }: { onClose: () => void }) {
  const refreshCatalog = useSession((s) => s.refreshCatalog);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<{
    target: string;
    ok: boolean;
    message: string;
    latencyMs: number;
  } | null>(null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [copiedUrl, setCopiedUrl] = useState<string | null>(null);

  const copyRemoteUrl = async (url: string) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopiedUrl(url);
      toast.success("已复制访问地址");
      window.setTimeout(() => setCopiedUrl(null), 1600);
    } catch {
      toast.error("复制失败");
    }
  };

  const [serverState, setServerState] = useState<AppSettingsResponse | null>(
    null,
  );
  const [form, setForm] = useState<AppSettingsPayload>({
    media_root: "",
    batch_provider: "codex",
    ask_provider: "codex",
    fast_provider: "codex",
    fallback_chain: "codex,claude,agy,opencode,openai_compat",
    openai_base_url: "https://api.openai.com/v1",
    openai_api_key: null,
    openai_fast_model: "gpt-4o-mini",
    openai_ask_model: "gpt-4o-mini",
    openai_batch_model: "gpt-4o-mini",
    openai_search_model: "",
    ffmpeg_bin: "",
    ffprobe_bin: "",
    ffsubsync_bin: "",
    ytdlp_bin: "",
    bbdown_bin: "",
    imcp_url: "",
    grammar_dir: "",
    feishu_study_dir: "",
    bilibili_sessdata: null,
    gh_sync_enabled: false,
    gh_sync_repo: "",
    gh_sync_token: null,
    gh_sync_device_name: "",
    sync_channel: "github",
    mcp_sync_enabled: false,
    mcp_sync_url: "",
    mcp_sync_device_name: "",
  });
  const [apiKeyDraft, setApiKeyDraft] = useState("");
  const [editingApiKey, setEditingApiKey] = useState(false);
  const [sessdataDraft, setSessdataDraft] = useState("");
  const [editingSessdata, setEditingSessdata] = useState(false);
  const [ghTokenDraft, setGhTokenDraft] = useState("");
  const [editingGhToken, setEditingGhToken] = useState(false);
  const [ghStatus, setGhStatus] = useState<GitHubSyncStatus | null>(null);
  const [ghTesting, setGhTesting] = useState(false);
  const [ghSyncing, setGhSyncing] = useState(false);
  const [ghTestResult, setGhTestResult] = useState<GitHubSyncTestResult | null>(
    null,
  );
  const [mcpPairing, setMcpPairing] = useState<McpPairingStatus | null>(null);
  const [mcpPairingBusy, setMcpPairingBusy] = useState(false);

  // 剧库目录：实时校验 + 内置文件夹选择器
  const [mediaCheck, setMediaCheck] = useState<MediaRootInspection | null>(null);
  const [checkingMedia, setCheckingMedia] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerData, setPickerData] = useState<BrowseDirsResponse | null>(null);
  const [pickerLoading, setPickerLoading] = useState(false);

  useEffect(() => {
    const target = form.media_root.trim();
    if (!target) {
      setMediaCheck(null);
      setCheckingMedia(false);
      return;
    }
    let cancelled = false;
    setCheckingMedia(true);
    const timer = window.setTimeout(() => {
      echoApi
        .inspectMediaRoot(target)
        .then((res) => {
          if (!cancelled) setMediaCheck(res);
        })
        .catch(() => {
          if (!cancelled) setMediaCheck(null);
        })
        .finally(() => {
          if (!cancelled) setCheckingMedia(false);
        });
    }, 450);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [form.media_root]);

  const loadPicker = async (path: string) => {
    setPickerLoading(true);
    try {
      setPickerData(await echoApi.browseDirs(path));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "读取目录失败");
    } finally {
      setPickerLoading(false);
    }
  };

  const openPicker = () => {
    setPickerOpen(true);
    void loadPicker(form.media_root.trim());
  };

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    echoApi
      .getSettings()
      .then((res) => {
        if (cancelled) return;
        setServerState(res);
        setForm({
          media_root: res.media_root,
          batch_provider: res.batch_provider,
          ask_provider: res.ask_provider,
          fast_provider: res.fast_provider,
          fallback_chain: res.fallback_chain,
          openai_base_url: res.openai_base_url,
          openai_api_key: null,
          openai_fast_model: res.openai_fast_model,
          openai_ask_model: res.openai_ask_model,
          openai_batch_model: res.openai_batch_model,
          openai_search_model: res.openai_search_model ?? "",
          ffmpeg_bin: res.ffmpeg_bin,
          ffprobe_bin: res.ffprobe_bin,
          ffsubsync_bin: res.ffsubsync_bin,
          ytdlp_bin: res.ytdlp_bin,
          bbdown_bin: res.bbdown_bin,
          imcp_url: res.imcp_url,
          grammar_dir: res.grammar_dir ?? "",
          feishu_study_dir: res.feishu_study_dir ?? "",
          bilibili_sessdata: null,
          gh_sync_enabled: Boolean(res.gh_sync_enabled),
          gh_sync_repo: res.gh_sync_repo ?? "",
          gh_sync_token: null,
          gh_sync_device_name: res.gh_sync_device_name ?? "",
          sync_channel: res.sync_channel ?? "github",
          mcp_sync_enabled: Boolean(res.mcp_sync_enabled),
          mcp_sync_url: res.mcp_sync_url ?? "",
          mcp_sync_device_name: res.mcp_sync_device_name ?? "",
        });
        void echoApi
          .getSyncStatus()
          .then((st) => {
            if (!cancelled) setGhStatus(st);
          })
          .catch(() => {
            // ignore status errors while loading settings
          });
      })
      .catch((err) => {
        if (!cancelled) {
          toast.error(err instanceof Error ? err.message : "读取设置失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const usesOpenAI =
    form.ask_provider === "openai_compat" ||
    form.batch_provider === "openai_compat" ||
    form.fast_provider === "openai_compat";

  const activeCli = [
    form.ask_provider,
    form.batch_provider,
    form.fast_provider,
  ].find((p) => p !== "openai_compat" && p !== "offline");

  const optionLabel = (value: string, base: string) => {
    if (!serverState) return base;
    const ready = Boolean(serverState.ai_channels[value]);
    return ready ? `${base} ✓` : base;
  };

  const persistDraftSettings = async (): Promise<AppSettingsResponse> => {
    const updated = await echoApi.updateSettings({
      ...form,
      openai_api_key: apiKeyDraft.trim() !== "" ? apiKeyDraft.trim() : null,
      bilibili_sessdata:
        sessdataDraft.trim() !== "" ? sessdataDraft.trim() : null,
      gh_sync_token: ghTokenDraft.trim() !== "" ? ghTokenDraft.trim() : null,
    });
    setServerState(updated);
    if (apiKeyDraft.trim() !== "") setApiKeyDraft("");
    if (sessdataDraft.trim() !== "") setSessdataDraft("");
    if (ghTokenDraft.trim() !== "") {
      setGhTokenDraft("");
      setEditingGhToken(false);
    }
    return updated;
  };

  const handleTestGh = async () => {
    setGhTesting(true);
    setGhTestResult(null);
    try {
      await persistDraftSettings();
      const res = await echoApi.testSync();
      setGhTestResult(res);
      if (res.ok) toast.success(res.message);
      else toast.error(res.message);
    } catch (err) {
      const message = err instanceof Error ? err.message : "测试连接失败";
      setGhTestResult({ ok: false, message });
      toast.error(message);
    } finally {
      setGhTesting(false);
    }
  };

  const handleRunGhSync = async () => {
    setGhSyncing(true);
    setGhTestResult(null);
    try {
      await persistDraftSettings();
      const status = await echoApi.runSync();
      setGhStatus(status);
      if (status.last_error) {
        toast.error(`同步失败：${status.last_error}`);
      } else {
        const merged =
          (status.last_result?.bookmarks_added ?? 0) +
          (status.last_result?.bookmarks_updated ?? 0) +
          (status.last_result?.bookmarks_deleted ?? 0) +
          (status.last_result?.notes_added ?? 0) +
          (status.last_result?.notes_updated ?? 0) +
          (status.last_result?.notes_deleted ?? 0) +
          (status.last_result?.grammar_updated ?? 0);
        toast.success(
          `同步完成${status.last_result?.pushed ? " · 已上传本机快照" : ""}${merged > 0 ? ` · 合并 ${merged} 项` : ""}`,
        );
        void useSession.getState().syncBookmarksFromServer();
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "同步失败");
    } finally {
      setGhSyncing(false);
    }
  };

  const handleMcpPair = async () => {
    setMcpPairingBusy(true);
    setMcpPairing(null);
    try {
      await persistDraftSettings();
      const start = await echoApi.startMcpPairing(form.mcp_sync_url);
      setMcpPairing(start);
      // The backend waits up to 180s for the browser callback; poll every 2s.
      for (let i = 0; i < 90; i += 1) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const st = await echoApi.getMcpPairingStatus();
        setMcpPairing(st);
        if (st.status !== "pending") {
          if (st.status === "success") {
            toast.success(st.message);
            const refreshed = await echoApi.getSettings();
            setServerState(refreshed);
            void echoApi
              .getSyncStatus()
              .then(setGhStatus)
              .catch(() => {});
          } else {
            toast.error(st.message);
          }
          break;
        }
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "配对失败");
    } finally {
      setMcpPairingBusy(false);
    }
  };

  const handleMcpUnpair = async () => {
    try {
      await echoApi.unpairMcp();
      const refreshed = await echoApi.getSettings();
      setServerState(refreshed);
      setMcpPairing(null);
      toast.success("已断开 MCP 配对");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "断开失败");
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const updated = await echoApi.updateSettings({
        ...form,
        openai_api_key: apiKeyDraft.trim() !== "" ? apiKeyDraft.trim() : null,
        bilibili_sessdata:
          sessdataDraft.trim() !== "" ? sessdataDraft.trim() : null,
        gh_sync_token: ghTokenDraft.trim() !== "" ? ghTokenDraft.trim() : null,
      });
      setServerState(updated);
      setApiKeyDraft("");
      setSessdataDraft("");
      setGhTokenDraft("");
      setEditingGhToken(false);
      void refreshCatalog();
      toast.success("已保存");
      if (mediaCheck && (mediaCheck.error || !mediaCheck.is_dir)) {
        toast.warning("剧库目录当前不可用，剧库列表会是空的");
      }
      onClose();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleTest = async (providerToTest: string) => {
    setTesting(providerToTest);
    setTestResult(null);
    try {
      // Persist latest Base URL / Model / API Key edits first when testing openai_compat
      if (providerToTest === "openai_compat") {
        const updated = await echoApi.updateSettings({
          ...form,
          openai_api_key: apiKeyDraft.trim() !== "" ? apiKeyDraft.trim() : null,
        });
        setServerState(updated);
        setApiKeyDraft("");
      }
      const res = await echoApi.testAiChannel(providerToTest);
      setTestResult({
        target: providerToTest,
        ok: res.ok,
        message: res.message,
        latencyMs: res.latency_ms,
      });
    } catch (err) {
      setTestResult({
        target: providerToTest,
        ok: false,
        message: err instanceof Error ? err.message : "连接失败",
        latencyMs: 0,
      });
    } finally {
      setTesting(null);
    }
  };

  const handleCliLogin = async (provider: string) => {
    try {
      const res = await echoApi.openCliTerminal(provider);
      if (res.ok) {
        toast.info(`已打开终端，请执行 ${res.command} 完成授权`);
      } else {
        await navigator.clipboard.writeText(res.command);
        toast.info(`已复制命令「${res.command}」，请在终端运行登录`);
      }
    } catch {
      toast.error("唤起终端失败");
    }
  };

  const installedToolsCount = serverState
    ? TOOL_SPECS.filter((t) => serverState.tools[t.key]).length
    : 0;

  return (
    <>
      <header className="flex h-14 shrink-0 items-center justify-between seam-b px-6">
        <DialogTitle className="font-display text-lg font-medium tracking-wide text-foreground">
          设置
        </DialogTitle>
        <DialogDescription className="sr-only">
          配置 AI 通道、OpenAI 接口密钥与本地剧库目录
        </DialogDescription>
        <DialogClose
          className="grid size-8 place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          aria-label="关闭"
          data-ocid="settings.close_button"
        >
          <X className="size-4" />
        </DialogClose>
      </header>

      {loading ? (
        <div className="flex flex-1 items-center justify-center">
          <Loader2 className="size-5 animate-spin text-muted-foreground" />
        </div>
      ) : (
        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto scrollbar-thin px-6 py-5">
          {/* 1. AI Channels */}
          <section className="space-y-3.5">
            <div className="flex items-center gap-1.5">
              <h3 className="text-xs font-medium text-foreground">AI 通道</h3>
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    tabIndex={-1}
                    className="inline-flex text-muted-foreground/65 hover:text-foreground"
                  >
                    <CircleAlert className="size-3.5" />
                  </button>
                </TooltipTrigger>
                <TooltipContent side="right" className="max-w-64 text-xs">
                  CLI 通道直接复用本机终端已登录的订阅态（无需在软件内填密码）；打勾代表本机已检测到对应命令。
                </TooltipContent>
              </Tooltip>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="space-y-1.5">
                <FieldLabel
                  label="对话"
                  tip="右侧面板日常提问、语法解析使用的通道"
                />
                <select
                  value={form.ask_provider}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, ask_provider: e.target.value }))
                  }
                  className={SELECT_CLS}
                  data-ocid="settings.ask_provider.select"
                >
                  {PROVIDERS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {optionLabel(p.value, p.label)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1.5">
                <FieldLabel
                  label="校准"
                  tip="整集短语提取与「重算本句」使用的通道"
                />
                <select
                  value={form.batch_provider}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, batch_provider: e.target.value }))
                  }
                  className={SELECT_CLS}
                  data-ocid="settings.batch_provider.select"
                >
                  {PROVIDERS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {optionLabel(p.value, p.label)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1.5">
                <FieldLabel
                  label="查词"
                  tip="点击单词时结合台词补充语境释义使用的通道"
                />
                <select
                  value={form.fast_provider}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, fast_provider: e.target.value }))
                  }
                  className={SELECT_CLS}
                  data-ocid="settings.fast_provider.select"
                >
                  <option value="offline">仅本地词典（即时）</option>
                  {PROVIDERS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {optionLabel(p.value, p.label)}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {activeCli && (
              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                <button
                  type="button"
                  disabled={testing !== null}
                  onClick={() => void handleTest(activeCli)}
                  data-ocid="settings.test_ai.button"
                  className="inline-flex h-7 items-center gap-1.5 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted disabled:opacity-50"
                >
                  {testing === activeCli ? (
                    <Loader2 className="size-3 animate-spin text-primary" />
                  ) : (
                    <Play className="size-3 text-primary" />
                  )}
                  <span>测试 {activeCli}</span>
                </button>

                <button
                  type="button"
                  onClick={() => void handleCliLogin(activeCli)}
                  className="inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-xs text-muted-foreground transition-smooth hover:bg-secondary hover:text-foreground"
                >
                  <Terminal className="size-3" />
                  <span>终端登录 {activeCli}</span>
                </button>

                {testResult && testResult.target === activeCli && (
                  <span
                    className={cn(
                      "text-xs",
                      testResult.ok ? "text-primary" : "text-destructive",
                    )}
                  >
                    {testResult.message}
                    {testResult.latencyMs > 0
                      ? ` (${testResult.latencyMs}ms)`
                      : ""}
                  </span>
                )}
              </div>
            )}
          </section>

          {/* 2. OpenAI Compatible Endpoint — clean & standard */}
          {usesOpenAI && (
            <section className="space-y-3 seam-t pt-5">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-medium text-foreground">
                  OpenAI 兼容接口
                </h3>
                <button
                  type="button"
                  disabled={testing !== null}
                  onClick={() => void handleTest("openai_compat")}
                  data-ocid="settings.test_openai.button"
                  className="inline-flex h-7 items-center gap-1.5 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted disabled:opacity-50"
                >
                  {testing === "openai_compat" ? (
                    <Loader2 className="size-3 animate-spin text-primary" />
                  ) : (
                    <Play className="size-3 text-primary" />
                  )}
                  <span>测试接口</span>
                </button>
              </div>
              {testResult && testResult.target === "openai_compat" && (
                <div
                  className={cn(
                    "text-xs",
                    testResult.ok ? "text-primary" : "text-destructive",
                  )}
                >
                  {testResult.message}
                  {testResult.latencyMs > 0
                    ? ` (${testResult.latencyMs}ms)`
                    : ""}
                </div>
              )}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <FieldLabel label="Base URL" />
                  <input
                    type="text"
                    value={form.openai_base_url}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, openai_base_url: e.target.value }))
                    }
                    placeholder="https://api.openai.com/v1"
                    className={INPUT_CLS}
                  />
                </div>
                <div className="space-y-1.5">
                  <FieldLabel label="API Key" />
                  {serverState?.openai_api_key_set && !editingApiKey ? (
                    <div className="flex h-9 items-center justify-between gap-2 rounded-md border bg-secondary/40 px-3 text-xs">
                      <span className="truncate font-mono text-foreground">
                        已保存 ({serverState.openai_api_key_masked})
                      </span>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingApiKey(true);
                          setApiKeyDraft("");
                        }}
                        className="shrink-0 text-[11px] text-primary hover:underline"
                      >
                        更换
                      </button>
                    </div>
                  ) : (
                    <div className="flex items-center gap-1.5">
                      <input
                        type="password"
                        value={apiKeyDraft}
                        onChange={(e) => setApiKeyDraft(e.target.value)}
                        placeholder="粘贴 API Key (sk-...)"
                        className={INPUT_CLS}
                        data-ocid="settings.api_key.input"
                      />
                      {serverState?.openai_api_key_set && (
                        <button
                          type="button"
                          onClick={() => {
                            setEditingApiKey(false);
                            setApiKeyDraft("");
                          }}
                          className="shrink-0 px-1.5 text-[11px] text-muted-foreground hover:text-foreground"
                        >
                          取消
                        </button>
                      )}
                    </div>
                  )}
                </div>
                <div className="space-y-1.5">
                  <FieldLabel
                    label="问答模型"
                    tip="右侧 AI 追问面板日常提问与语法解析使用的模型"
                  />
                  <input
                    type="text"
                    value={form.openai_ask_model}
                    onChange={(e) => {
                      const val = e.target.value;
                      setForm((f) => ({
                        ...f,
                        openai_ask_model: val,
                      }));
                    }}
                    placeholder="gpt-4o-mini"
                    className={INPUT_CLS}
                    data-ocid="settings.ask_model.input"
                  />
                </div>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <FieldLabel
                    label="快速模型"
                    tip="点词查词、结合台词补充语境释义使用的模型"
                  />
                  <input
                    type="text"
                    value={form.openai_fast_model}
                    onChange={(e) =>
                      setForm((f) => ({
                        ...f,
                        openai_fast_model: e.target.value,
                      }))
                    }
                    placeholder="gpt-4o-mini"
                    className={INPUT_CLS}
                    data-ocid="settings.fast_model.input"
                  />
                </div>
                <div className="space-y-1.5">
                  <FieldLabel
                    label="批处理模型"
                    tip="整集短语提取与「重算本句」使用的模型"
                  />
                  <input
                    type="text"
                    value={form.openai_batch_model}
                    onChange={(e) =>
                      setForm((f) => ({
                        ...f,
                        openai_batch_model: e.target.value,
                      }))
                    }
                    placeholder="gpt-4o-mini"
                    className={INPUT_CLS}
                    data-ocid="settings.batch_model.input"
                  />
                </div>
                <div className="space-y-1.5">
                  <FieldLabel
                    label="联网检索模型（选填）"
                    tip="AI 追问按需联网搜索时使用的模型：须支持 Responses API 服务端的 web_search 工具（如 MiniMax-M3.1-Flash / DeepSeek-Flash）。留空则复用上面的「问答模型」；与问答共用同一份 Base URL 和 API Key。"
                  />
                  <input
                    type="text"
                    value={form.openai_search_model ?? ""}
                    onChange={(e) =>
                      setForm((f) => ({
                        ...f,
                        openai_search_model: e.target.value,
                      }))
                    }
                    placeholder={
                      serverState?.openai_search_model_effective
                        ? `留空 = 复用问答模型（${serverState.openai_search_model_effective}）`
                        : "留空 = 复用问答模型"
                    }
                    className={INPUT_CLS}
                    data-ocid="settings.search_model.input"
                  />
                </div>
              </div>
            </section>
          )}

          {/* 3. Paths */}
          <section className="space-y-3 seam-t pt-5">
            <h3 className="text-xs font-medium text-foreground">目录与同步</h3>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5 sm:col-span-2">
                <FieldLabel
                  label="剧库目录"
                  tip="扫描本地视频与 .echo.cache.json 缓存的根目录，随时可以改成别的盘或别的文件夹"
                />
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={form.media_root}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, media_root: e.target.value }))
                    }
                    placeholder="如 F:/剧库"
                    className={INPUT_CLS}
                    data-ocid="settings.media_root.input"
                  />
                  <button
                    type="button"
                    onClick={openPicker}
                    data-ocid="settings.media_root.browse.button"
                    className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-md border bg-secondary px-3 text-xs text-foreground transition-smooth hover:bg-muted"
                  >
                    <FolderOpen className="size-3.5 text-primary" />
                    <span>浏览…</span>
                  </button>
                </div>
                {checkingMedia ? (
                  <p className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                    <Loader2 className="size-3 animate-spin" aria-hidden />
                    正在检查该目录…
                  </p>
                ) : mediaCheck ? (
                  mediaCheck.error ? (
                    <p
                      className="text-[11px] text-destructive"
                      data-ocid="settings.media_root.error"
                    >
                      {mediaCheck.error}
                    </p>
                  ) : mediaCheck.video_count === 0 ? (
                    <p className="text-[11px] text-muted-foreground">
                      目录存在，但里面没有视频文件（可以再往下一层选）
                    </p>
                  ) : (
                    <p
                      className="text-[11px] text-primary"
                      data-ocid="settings.media_root.status"
                    >
                      找到 {mediaCheck.video_count} 个视频 ·{" "}
                      {mediaCheck.cache_count} 个已带精读缓存
                      {mediaCheck.truncated ? "（目录很大，仅统计了一部分）" : ""}
                    </p>
                  )
                ) : null}
              </div>
              <div className="space-y-1.5">
                <FieldLabel
                  label="B 站 SESSDATA"
                  tip="选填：填入浏览器 B 站 Cookie 中的 SESSDATA 值，可拉取 B 站官方 AI 字幕与高码率流"
                />
                {serverState?.bilibili_sessdata_set && !editingSessdata ? (
                  <div className="flex h-9 items-center justify-between gap-2 rounded-md border bg-secondary/40 px-3 text-xs">
                    <span className="truncate font-mono text-foreground">
                      已保存 ({serverState.bilibili_sessdata_masked})
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setEditingSessdata(true);
                        setSessdataDraft("");
                      }}
                      className="shrink-0 text-[11px] text-primary hover:underline"
                    >
                      更换
                    </button>
                  </div>
                ) : (
                  <input
                    type="password"
                    value={sessdataDraft}
                    onChange={(e) => setSessdataDraft(e.target.value)}
                    placeholder="选填（未填写）"
                    className={INPUT_CLS}
                  />
                )}
              </div>
              <div className="space-y-1.5">
                <FieldLabel
                  label="蓝宝书语法簇目录"
                  tip="存放 Codex 提取出的 index.json 与 clusters/*.md 的目录（默认 backend/.data/grammar）"
                />
                <input
                  type="text"
                  value={form.grammar_dir ?? ""}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, grammar_dir: e.target.value }))
                  }
                  placeholder="默认 .data/grammar"
                  className={INPUT_CLS}
                />
              </div>
              <div className="space-y-1.5">
                <FieldLabel
                  label="本机飞书学习目录"
                  tip="可选：填写本机 feishu-study 目录路径，点同步或点播语法时直接写入 inbox/"
                />
                <input
                  type="text"
                  value={form.feishu_study_dir ?? ""}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, feishu_study_dir: e.target.value }))
                  }
                  placeholder={
                    serverState?.feishu_inbox_detected
                      ? "已自动识别 ~/feishu-study"
                      : "如 C:/Users/用户名/feishu-study（选填）"
                  }
                  className={INPUT_CLS}
                />
              </div>
              <div className="space-y-1.5 sm:col-span-2">
                <FieldLabel
                  label="MCP 同步地址"
                  tip="可选：用于推送每日精读笔记的本地或远程接收地址"
                />
                <input
                  type="text"
                  value={form.imcp_url}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, imcp_url: e.target.value }))
                  }
                  placeholder="选填"
                  className={INPUT_CLS}
                />
              </div>
            </div>
          </section>

          {/* 3a. Multi-device sync via private GitHub repository */}
          <section className="space-y-3 seam-t pt-5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Cloud className="size-3.5 text-primary" />
                <h3 className="text-xs font-medium text-foreground">
                  跨设备同步
                </h3>
              </div>
              <label className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 text-[11px] text-muted-foreground">
                <input
                  type="checkbox"
                  checked={Boolean(
                    form.sync_channel === "mcp"
                      ? form.mcp_sync_enabled
                      : form.gh_sync_enabled,
                  )}
                  onChange={(e) =>
                    setForm((f) =>
                      f.sync_channel === "mcp"
                        ? { ...f, mcp_sync_enabled: e.target.checked }
                        : { ...f, gh_sync_enabled: e.target.checked },
                    )
                  }
                  className="size-3.5 accent-[var(--primary)]"
                  data-ocid="settings.sync.enabled.checkbox"
                />
                <span>启用自动同步</span>
              </label>
            </div>

            <div className="flex items-center gap-2 text-[11px]">
              <span className="shrink-0 text-muted-foreground">同步渠道</span>
              <select
                value={form.sync_channel ?? "github"}
                onChange={(e) =>
                  setForm((f) => ({ ...f, sync_channel: e.target.value }))
                }
                className="h-7 rounded-md border bg-background px-2 text-[11px] text-foreground"
                data-ocid="settings.sync.channel.select"
              >
                <option value="mcp">林埃 MCP（推荐 · 实时串联语言库）</option>
                <option value="github">GitHub 私有仓库（备用）</option>
              </select>
            </div>

            {form.sync_channel !== "mcp" && (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <FieldLabel
                  label="数据仓库（owner/repo）"
                  tip="单独新建一个 Private 私有仓库存放学习数据，不要使用公开仓库；首次同步会自动创建 devices/ 目录"
                />
                <input
                  type="text"
                  value={form.gh_sync_repo ?? ""}
                  onChange={(e) =>
                    setForm((f) => ({ ...f, gh_sync_repo: e.target.value }))
                  }
                  placeholder="yourname/koma-study-data"
                  className={INPUT_CLS}
                  data-ocid="settings.gh_sync.repo.input"
                />
              </div>
              <div className="space-y-1.5">
                <FieldLabel
                  label="设备名称（选填）"
                  tip="留空则使用电脑主机名；两台电脑使用不同名称便于辨认"
                />
                <input
                  type="text"
                  value={form.gh_sync_device_name ?? ""}
                  onChange={(e) =>
                    setForm((f) => ({
                      ...f,
                      gh_sync_device_name: e.target.value,
                    }))
                  }
                  placeholder={
                    ghStatus?.device_name
                      ? `默认：${ghStatus.device_name}`
                      : "留空使用电脑名"
                  }
                  className={INPUT_CLS}
                  data-ocid="settings.gh_sync.device.input"
                />
              </div>
              <div className="space-y-1.5 sm:col-span-2">
                <FieldLabel
                  label="细粒度访问令牌（Fine-grained PAT，可设为无到期时间）"
                  tip="仅授权该数据仓库的 Contents: Read and write；令牌只保存在本机 .env 中"
                />
                {serverState?.gh_sync_token_set && !editingGhToken ? (
                  <div className="flex h-9 items-center justify-between gap-2 rounded-md border bg-secondary/40 px-3 text-xs">
                    <span className="truncate font-mono text-foreground">
                      已保存 ({serverState.gh_sync_token_masked})
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        setEditingGhToken(true);
                        setGhTokenDraft("");
                      }}
                      className="shrink-0 text-[11px] text-primary hover:underline"
                    >
                      更换
                    </button>
                  </div>
                ) : (
                  <input
                    type="password"
                    value={ghTokenDraft}
                    onChange={(e) => setGhTokenDraft(e.target.value)}
                    placeholder="github_pat_…"
                    className={INPUT_CLS}
                    data-ocid="settings.gh_sync.token.input"
                  />
                )}
              </div>
            </div>
            )}

            {form.sync_channel === "mcp" && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <FieldLabel
                    label="MCP 同步地址"
                    tip="林埃 i MCP 的公网入口，默认 https://i.ilynx.date/mcp；走自有隧道，国内无需代理"
                  />
                  <input
                    type="text"
                    value={form.mcp_sync_url ?? ""}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, mcp_sync_url: e.target.value }))
                    }
                    placeholder="https://i.ilynx.date/mcp"
                    className={INPUT_CLS}
                    data-ocid="settings.mcp_sync.url.input"
                  />
                </div>
                <div className="space-y-1.5">
                  <FieldLabel
                    label="设备名称（选填）"
                    tip="留空则使用电脑主机名；两台电脑使用不同名称便于辨认"
                  />
                  <input
                    type="text"
                    value={form.mcp_sync_device_name ?? ""}
                    onChange={(e) =>
                      setForm((f) => ({
                        ...f,
                        mcp_sync_device_name: e.target.value,
                      }))
                    }
                    placeholder={
                      ghStatus?.device_name
                        ? `默认：${ghStatus.device_name}`
                        : "留空使用电脑名"
                    }
                    className={INPUT_CLS}
                    data-ocid="settings.mcp_sync.device.input"
                  />
                </div>
                <div className="space-y-1.5 sm:col-span-2">
                  <FieldLabel
                    label="配对状态"
                    tip="点「配对」会打开浏览器授权页，输入口令后自动回连；令牌只保存在本机，每小时自动刷新"
                  />
                  <div className="flex h-9 items-center justify-between gap-2 rounded-md border bg-secondary/40 px-3 text-xs">
                    <span className="truncate font-mono text-foreground">
                      {serverState?.mcp_sync_paired
                        ? `已配对 (${serverState.mcp_sync_token_masked})`
                        : "未配对"}
                    </span>
                    <div className="flex shrink-0 items-center gap-2">
                      <button
                        type="button"
                        disabled={mcpPairingBusy || saving}
                        onClick={() => void handleMcpPair()}
                        className="text-[11px] text-primary hover:underline disabled:opacity-50"
                        data-ocid="settings.mcp_sync.pair.button"
                      >
                        {mcpPairingBusy
                          ? "配对中…"
                          : serverState?.mcp_sync_paired
                            ? "重新配对"
                            : "配对"}
                      </button>
                      {serverState?.mcp_sync_paired && (
                        <button
                          type="button"
                          disabled={mcpPairingBusy || saving}
                          onClick={() => void handleMcpUnpair()}
                          className="text-[11px] text-muted-foreground hover:underline disabled:opacity-50"
                          data-ocid="settings.mcp_sync.unpair.button"
                        >
                          断开
                        </button>
                      )}
                    </div>
                  </div>
                  {mcpPairing && mcpPairing.status === "pending" && (
                    <p className="text-[11px] leading-relaxed text-muted-foreground">
                      等待浏览器授权…若未自动打开，请手动访问：
                      <a
                        href={mcpPairing.authorize_url}
                        target="_blank"
                        rel="noreferrer"
                        className="break-all text-primary hover:underline"
                      >
                        {mcpPairing.authorize_url}
                      </a>
                    </p>
                  )}
                  {mcpPairing &&
                    mcpPairing.status !== "pending" &&
                    mcpPairing.status !== "idle" && (
                      <p
                        className={cn(
                          "text-[11px]",
                          mcpPairing.status === "success"
                            ? "text-primary"
                            : "text-destructive",
                        )}
                        data-ocid="settings.mcp_sync.pair_result"
                      >
                        {mcpPairing.message}
                      </p>
                    )}
                </div>
              </div>
            )}

            <div className="space-y-2 rounded-lg border bg-background/50 p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="min-w-0 text-[11px] text-muted-foreground">
                  {ghStatus?.last_error ? (
                    <span
                      className="text-destructive"
                      data-ocid="settings.gh_sync.error"
                    >
                      上次同步失败：{ghStatus.last_error}
                    </span>
                  ) : ghStatus?.last_sync_at ? (
                    <span data-ocid="settings.gh_sync.status">
                      上次同步：{formatSyncTime(ghStatus.last_sync_at)} ·{" "}
                      {summarizeSyncResult(ghStatus.last_result)}
                    </span>
                  ) : (
                    <span>
                      尚未同步；启用后会在启动时、数据变动后以及定时自动合并和上传。
                    </span>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <button
                    type="button"
                    disabled={ghTesting || saving || ghSyncing}
                    onClick={() => void handleTestGh()}
                    data-ocid="settings.gh_sync.test.button"
                    className="inline-flex h-7 items-center gap-1 rounded-md bg-secondary px-2.5 text-[11px] text-foreground transition-smooth hover:bg-muted disabled:opacity-50"
                  >
                    {ghTesting ? (
                      <Loader2 className="size-3 animate-spin" />
                    ) : (
                      <CircleCheck className="size-3" />
                    )}
                    <span>测试连接</span>
                  </button>
                  <button
                    type="button"
                    disabled={ghSyncing || saving || ghTesting}
                    onClick={() => void handleRunGhSync()}
                    data-ocid="settings.gh_sync.run.button"
                    className="inline-flex h-7 items-center gap-1 rounded-md bg-primary px-2.5 text-[11px] font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-50"
                  >
                    {ghSyncing ? (
                      <Loader2 className="size-3 animate-spin" />
                    ) : (
                      <RefreshCw className="size-3" />
                    )}
                    <span>立即同步</span>
                  </button>
                </div>
              </div>
              {ghTestResult && (
                <p
                  className={cn(
                    "text-[11px] leading-relaxed",
                    ghTestResult.ok ? "text-primary" : "text-destructive",
                  )}
                  data-ocid="settings.gh_sync.test_result"
                >
                  {ghTestResult.message}
                </p>
              )}
              <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                同步范围：收藏词句（含附注与复习进度）、知识笔记、语法笔记与掌握度。每台设备保存一份明文
                JSON 快照，按条目取较新版本合并，删除也会同步；视频与缓存不参与同步。
                {form.sync_channel === "mcp"
                  ? "MCP 渠道把快照存放在常开的林埃 i MCP 上，写入即实时汇入语言知识库，无需 GitHub 仓库与令牌；配对一次即可，令牌每小时自动刷新。"
                  : "GitHub 渠道在私有仓库的 devices/ 下存放快照。在 GitHub「Settings → Developer settings → Personal access tokens → Fine-grained tokens」新建令牌：Repository access 只选该私有仓库，Permissions 授予 Contents: Read and write，Expiration 可选 No expiration。"}
              </p>
            </div>
          </section>

          {/* 3b. iPad Remote Access (Tailscale & LAN) */}
          <section className="space-y-2.5 seam-t pt-5">
            <div className="flex items-center gap-1.5">
              <Smartphone className="size-3.5 text-primary" />
              <h3 className="text-xs font-medium text-foreground">
                iPad 异地与局域网连接
              </h3>
            </div>

            <div className="rounded-lg border bg-background/50 p-3 space-y-2 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="shrink-0 text-muted-foreground">
                  Tailscale 异地地址
                </span>
                {serverState?.tailscale_url ? (
                  <button
                    type="button"
                    onClick={() =>
                      void copyRemoteUrl(serverState.tailscale_url ?? "")
                    }
                    className="inline-flex min-w-0 items-center gap-1.5 rounded bg-primary/10 px-2 py-0.5 font-mono text-[11px] text-primary transition-smooth hover:bg-primary/18"
                  >
                    <span className="truncate">{serverState.tailscale_url}</span>
                    {copiedUrl === serverState.tailscale_url ? (
                      <Check className="size-3 shrink-0" />
                    ) : (
                      <Copy className="size-3 shrink-0" />
                    )}
                  </button>
                ) : (
                  <span className="text-[11px] text-muted-foreground">
                    未检测到 Tailscale（电脑与 iPad 登录同一 Tailscale 后自动显示）
                  </span>
                )}
              </div>

              {serverState?.lan_url && (
                <div className="flex items-center justify-between gap-2">
                  <span className="shrink-0 text-muted-foreground">
                    同 Wi-Fi 局域网地址
                  </span>
                  <button
                    type="button"
                    onClick={() => void copyRemoteUrl(serverState.lan_url ?? "")}
                    className="inline-flex min-w-0 items-center gap-1.5 rounded bg-secondary px-2 py-0.5 font-mono text-[11px] text-foreground transition-smooth hover:bg-muted"
                  >
                    <span className="truncate">{serverState.lan_url}</span>
                    {copiedUrl === serverState.lan_url ? (
                      <Check className="size-3 shrink-0 text-primary" />
                    ) : (
                      <Copy className="size-3 shrink-0 text-muted-foreground" />
                    )}
                  </button>
                </div>
              )}

              <p className="text-[11px] leading-relaxed text-muted-foreground/80">
                在 iPad Safari 打开上方地址，点「分享 → 添加到主屏幕」即可全屏无地址栏使用。若首次连不上，双击根目录 allow-ipad-firewall.ps1 放行 8000 端口即可。
              </p>
            </div>
          </section>

          {/* 4. Collapsible Local Components & Custom Binaries */}
          <section className="seam-t pt-4">
            <button
              type="button"
              onClick={() => setAdvancedOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 text-xs text-muted-foreground transition-smooth hover:text-foreground"
            >
              {advancedOpen ? (
                <ChevronDown className="size-3.5" />
              ) : (
                <ChevronRight className="size-3.5" />
              )}
              <span>
                本地扩展组件（已就绪 {installedToolsCount}/{TOOL_SPECS.length}）
              </span>
            </button>

            {advancedOpen && serverState && (
              <div className="mt-3 space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  {TOOL_SPECS.map((t) => {
                    const ok = Boolean(serverState.tools[t.key]);
                    return (
                      <Tooltip key={t.key}>
                        <TooltipTrigger asChild>
                          <span
                            className={cn(
                              "inline-flex cursor-default items-center gap-1 rounded px-2 py-1 text-[11px]",
                              ok
                                ? "bg-primary/10 text-primary"
                                : "bg-secondary/60 text-muted-foreground",
                            )}
                          >
                            {ok && <CircleCheck className="size-3 shrink-0" />}
                            <span>{t.label}</span>
                          </span>
                        </TooltipTrigger>
                        <TooltipContent side="top" className="max-w-60 text-xs">
                          {t.tip}（{ok ? "本机已检测到" : "本机未安装，不影响常规看片"}）
                        </TooltipContent>
                      </Tooltip>
                    );
                  })}
                </div>

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  <input
                    type="text"
                    value={form.ffmpeg_bin}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, ffmpeg_bin: e.target.value }))
                    }
                    placeholder="FFmpeg 路径（选填）"
                    className={INPUT_CLS}
                  />
                  <input
                    type="text"
                    value={form.ffsubsync_bin}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, ffsubsync_bin: e.target.value }))
                    }
                    placeholder="ffsubsync 路径（选填）"
                    className={INPUT_CLS}
                  />
                  <input
                    type="text"
                    value={form.ytdlp_bin}
                    onChange={(e) =>
                      setForm((f) => ({ ...f, ytdlp_bin: e.target.value }))
                    }
                    placeholder="yt-dlp 路径（选填）"
                    className={INPUT_CLS}
                  />
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      <footer className="flex h-14 shrink-0 items-center justify-end gap-2 seam-t px-6">
        <button
          type="button"
          onClick={onClose}
          className="h-8 rounded-md px-3 text-xs text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground"
        >
          取消
        </button>
        <button
          type="button"
          disabled={loading || saving}
          onClick={() => void handleSave()}
          data-ocid="settings.save.button"
          className="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-4 text-xs font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-50"
        >
          {saving && <Loader2 className="size-3.5 animate-spin" />}
          <span>保存</span>
        </button>
      </footer>

      {/* 剧库目录：内置文件夹选择器（不依赖系统弹窗，浏览器 / iPad 也能用） */}
      <Dialog open={pickerOpen} onOpenChange={setPickerOpen}>
        <DialogContent
          showCloseButton={false}
          className="source-dialog flex h-[min(460px,80vh)] max-w-md flex-col gap-0 overflow-hidden border-0 p-0"
          data-ocid="settings.media_root_picker.dialog"
        >
          <header className="flex h-12 shrink-0 items-center justify-between seam-b px-4">
            <DialogTitle className="font-display text-sm font-medium text-foreground">
              选择剧库目录
            </DialogTitle>
            <DialogDescription className="sr-only">
              浏览本机文件夹，选中后设为剧库根目录
            </DialogDescription>
            <DialogClose
              className="grid size-7 place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground"
              aria-label="关闭"
              data-ocid="settings.media_root_picker.close_button"
            >
              <X className="size-4" />
            </DialogClose>
          </header>

          <div className="flex items-center gap-2 px-4 py-2">
            <button
              type="button"
              disabled={!pickerData?.parent || pickerLoading}
              onClick={() => void loadPicker(pickerData?.parent ?? "")}
              data-ocid="settings.media_root_picker.up.button"
              className="h-7 shrink-0 rounded-md bg-secondary px-2.5 text-xs text-foreground transition-smooth hover:bg-muted disabled:opacity-45"
            >
              上一级
            </button>
            <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted-foreground">
              {pickerData?.path || "此电脑"}
            </span>
          </div>

          <div className="min-h-0 flex-1 overflow-y-auto scrollbar-thin px-2 pb-2">
            {pickerLoading ? (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin text-primary" />
                正在读取目录…
              </div>
            ) : pickerData?.error ? (
              <p className="px-2 py-8 text-center text-xs text-destructive">
                {pickerData.error}
              </p>
            ) : pickerData && pickerData.dirs.length > 0 ? (
              <ul className="space-y-0.5">
                {pickerData.dirs.map((d, i) => (
                  <li key={d.path}>
                    <button
                      type="button"
                      onClick={() => void loadPicker(d.path)}
                      data-ocid={`settings.media_root_picker.dir.${i}`}
                      className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-foreground transition-smooth hover:bg-muted"
                    >
                      <Folder className="size-3.5 shrink-0 text-muted-foreground" />
                      <span className="min-w-0 truncate">{d.name}</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="px-2 py-8 text-center text-xs text-muted-foreground">
                这里没有子文件夹，可以直接选用当前目录
              </p>
            )}
          </div>

          <footer className="flex h-12 shrink-0 items-center justify-end gap-2 seam-t px-4">
            <button
              type="button"
              onClick={() => setPickerOpen(false)}
              className="h-8 rounded-md px-3 text-xs text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground"
            >
              取消
            </button>
            <button
              type="button"
              disabled={!pickerData?.path || pickerLoading}
              onClick={() => {
                const picked = pickerData?.path ?? "";
                if (!picked) return;
                setForm((f) => ({ ...f, media_root: picked }));
                setPickerOpen(false);
              }}
              data-ocid="settings.media_root_picker.select.button"
              className="inline-flex h-8 items-center gap-1.5 rounded-md bg-primary px-4 text-xs font-medium text-primary-foreground transition-smooth hover:opacity-90 disabled:opacity-50"
            >
              设为剧库目录
            </button>
          </footer>
        </DialogContent>
      </Dialog>
    </>
  );
}

export function SettingsDialog() {
  const open = useSession((s) => s.settingsOpen);
  const setOpen = useSession((s) => s.setOpen);

  return (
    <Dialog open={open} onOpenChange={(v) => setOpen("settingsOpen", v)}>
      <DialogContent
        showCloseButton={false}
        className="source-dialog flex h-[min(580px,85vh)] max-w-xl flex-col gap-0 overflow-hidden border-0 p-0 sm:max-w-xl"
        data-ocid="settings.dialog"
      >
        {open && <SettingsBody onClose={() => setOpen("settingsOpen", false)} />}
      </DialogContent>
    </Dialog>
  );
}
