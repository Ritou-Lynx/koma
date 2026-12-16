import { ApiError, echoApi } from "@/lib/api";
import {
  SUB_ACCEPT,
  SUB_EXT,
  VIDEO_ACCEPT,
  VIDEO_EXT,
  baseName,
  detectInput,
  extOf,
  formatDuration,
  formatSize,
  matchVideoUrl,
  stripQuotes,
} from "@/lib/source";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import type { Language, OnlineEpisodeItem, UrlProbeResponse } from "@/types/echo";
import { Check, CircleCheck, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";
import {
  Disclosure,
  ErrorLine,
  FileChip,
  FilePick,
  PrimaryButton,
  Segmented,
  TextField,
} from "./source/parts";

type Lang = "auto" | Language;
const EXT_HINT = VIDEO_EXT.map((e) => `.${e}`).join(" ");

export function OpenNewSource({ onDone }: { onDone: () => void }) {
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [drag, setDrag] = useState(false);
  const [lang, setLang] = useState<Lang>("auto");

  const [subFile, setSubFile] = useState<File | null>(null);
  const [subPathConfirmed, setSubPathConfirmed] = useState<string | null>(null);
  const [subPathDraft, setSubPathDraft] = useState("");
  const [subError, setSubError] = useState<string | null>(null);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [probeResult, setProbeResult] = useState<UrlProbeResponse | null>(null);
  const [selectedEpIndex, setSelectedEpIndex] = useState(0);
  const [checkedIndices, setCheckedIndices] = useState<number[]>([]);
  const [epFilter, setEpFilter] = useState("");

  const kind = file ? "file" : detectInput(text);
  const isLink = kind === "link";
  const linkHost = isLink ? matchVideoUrl(text) : null;
  const hint =
    kind === "file"
      ? "本地文件"
      : kind === "path"
        ? "本地路径"
        : isLink
          ? linkHost === "ja"
            ? "Bilibili 链接"
            : linkHost === "en"
              ? "YouTube 链接"
              : "链接"
          : null;

  const pickVideo = (f: File) => {
    if (!VIDEO_EXT.includes(extOf(f.name))) {
      setError(`不支持该格式，仅支持 ${EXT_HINT}`);
      return;
    }
    setError(null);
    setFile(f);
    setText("");
  };

  const pickSubFile = (f: File) => {
    if (!SUB_EXT.includes(extOf(f.name))) {
      setSubError("字幕仅支持 .srt .ass .ssa .vtt .lrc");
      return;
    }
    setSubError(null);
    setSubFile(f);
    setSubPathConfirmed(null);
    setSubPathDraft("");
  };

  const confirmSubPath = (raw: string) => {
    const clean = stripQuotes(raw);
    if (!SUB_EXT.includes(extOf(clean))) {
      setSubError("字幕仅支持 .srt .ass .ssa .vtt .lrc");
      return;
    }
    setSubError(null);
    setSubFile(null);
    setSubPathConfirmed(clean);
    setSubPathDraft("");
  };

  const loadSelectedOnlineEpisode = async (
    ep: OnlineEpisodeItem,
    colTitle: string,
    effectiveLang: Language | null,
  ) => {
    setLoading(true);
    setError(null);
    try {
      const detail = await echoApi.loadUrlSource({
        url: ep.url,
        language: effectiveLang ?? linkHost,
        bvid: ep.bvid ?? null,
        cid: ep.cid ?? null,
        page: ep.page,
        episode_title: ep.title,
        collection_title: colTitle,
      });
      useSession.getState().applySessionDetail(detail);
      void useSession.getState().refreshCatalog();
      if (detail.warnings?.length && detail.data.cues.length === 0) {
        toast.info(detail.warnings[0]);
      }
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "载入在线剧集失败");
    } finally {
      setLoading(false);
    }
  };

  const loadSelectedOnlineBatch = async (
    indices: number[],
    probe: UrlProbeResponse,
    effectiveLang: Language | null,
  ) => {
    const sorted = [...new Set(indices)].sort((a, b) => a - b);
    const chosenEpisodes = sorted
      .map((i) => probe.episodes[i])
      .filter((x): x is OnlineEpisodeItem => Boolean(x));
    if (chosenEpisodes.length === 0) return;

    if (chosenEpisodes.length === 1) {
      await loadSelectedOnlineEpisode(
        chosenEpisodes[0],
        probe.collection_title,
        effectiveLang,
      );
      return;
    }

    const activePos = Math.max(0, sorted.indexOf(selectedEpIndex));
    setLoading(true);
    setError(null);
    try {
      const detail = await echoApi.loadUrlBatch({
        episodes: chosenEpisodes,
        collection_title: probe.collection_title,
        active_index: activePos,
        language: effectiveLang ?? linkHost,
      });
      useSession.getState().applySessionDetail(detail);
      void useSession.getState().refreshCatalog();
      toast.success(
        `已导入 ${chosenEpisodes.length} 集至「本剧选集」，其余剧集正在后台依次归档缓存`,
      );
      if (detail.warnings?.length && detail.data.cues.length === 0) {
        toast.info(detail.warnings[0]);
      }
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : "批量导入剧集失败");
    } finally {
      setLoading(false);
    }
  };

  const toggleEpisodeChecked = (idx: number) => {
    setCheckedIndices((prev) => {
      if (prev.includes(idx)) {
        const next = prev.filter((i) => i !== idx);
        return next.length > 0 ? next : [idx];
      }
      return [...prev, idx].sort((a, b) => a - b);
    });
    setSelectedEpIndex(idx);
  };

  const filteredProbeEpisodes = useMemo(() => {
    if (!probeResult) return [];
    const q = epFilter.trim().toLowerCase();
    return probeResult.episodes
      .map((ep, idx) => ({ ep, idx }))
      .filter(({ ep }) => {
        if (!q) return true;
        return (
          String(ep.index).includes(q) ||
          ep.title.toLowerCase().includes(q) ||
          `p${ep.page}`.includes(q)
        );
      });
  }, [probeResult, epFilter]);

  const clearSub = () => {
    setSubFile(null);
    setSubPathConfirmed(null);
    setSubPathDraft("");
    setSubError(null);
  };

  const submit = async () => {
    if (loading) return;
    setError(null);

    const effectiveLang: Language | null = lang === "auto" ? null : lang;

    if (file) {
      setLoading(true);
      try {
        const detail = await echoApi.uploadSession({
          video: file,
          subtitle: subFile,
          language: effectiveLang,
        });
        useSession.getState().applySessionDetail(detail);
        void useSession.getState().refreshCatalog();
        onDone();
      } catch (err) {
        if (err instanceof ApiError && err.status === 0) {
          useSession
            .getState()
            .loadLocalBlobVideo(URL.createObjectURL(file), file.name);
          onDone();
        } else {
          setError(err instanceof Error ? err.message : "载入视频文件失败");
        }
      } finally {
        setLoading(false);
      }
      return;
    }

    const v = stripQuotes(text);
    if (kind === "path") {
      if (!VIDEO_EXT.includes(extOf(v))) {
        setError(`不支持该格式，仅支持 ${EXT_HINT}`);
        return;
      }
      setLoading(true);
      try {
        let resolvedSubPath =
          subPathConfirmed || stripQuotes(subPathDraft) || null;
        if (subFile && !resolvedSubPath) {
          const up = await echoApi.uploadSubtitle({
            file: subFile,
            video_path: v,
            language: effectiveLang,
            auto_align: false,
          });
          resolvedSubPath = up.subtitle_path ?? up.path ?? null;
        }
        const detail = await echoApi.loadSession({
          video_path: v,
          subtitle_path: resolvedSubPath,
          language: effectiveLang,
        });
        useSession.getState().applySessionDetail(detail, {
          videoPath: v,
          subtitlePath: resolvedSubPath,
        });
        void useSession.getState().refreshCatalog();
        onDone();
      } catch (err) {
        setError(
          err instanceof Error ? err.message : "无法读取该文件，请确认路径存在",
        );
      } finally {
        setLoading(false);
      }
      return;
    }

    if (kind === "link") {
      if (!linkHost && !/^https?:\/\//i.test(v)) {
        setError("暂不支持该链接，请使用 Bilibili 或 YouTube 视频链接");
        return;
      }
      setLoading(true);
      try {
        const probe = await echoApi.probeUrlSource(v);
        if (probe.episodes.length <= 1) {
          const single = probe.episodes[0];
          if (!single) {
            setError("未在该链接中解析到可播放剧集");
            return;
          }
          await loadSelectedOnlineEpisode(
            single,
            probe.collection_title,
            effectiveLang,
          );
          return;
        }
        // Multi-part / collection detected -> expand episode selector!
        const initIdx = probe.selected_index ?? 0;
        setProbeResult(probe);
        setSelectedEpIndex(initIdx);
        setCheckedIndices([initIdx]);
        setEpFilter("");
        if (probe.expired && probe.warnings[0]) {
          toast.info(probe.warnings[0]);
        }
      } catch (err) {
        setError(err instanceof Error ? err.message : "解析在线链接失败");
      } finally {
        setLoading(false);
      }
      return;
    }

    setError("请输入本地视频路径（如 F:\\剧库\\EP01.mkv），或 Bilibili / YouTube 链接");
  };

  const activeSubChipName = subFile
    ? subFile.name
    : subPathConfirmed
      ? baseName(subPathConfirmed)
      : null;

  return (
    <section aria-labelledby="source-new" className="space-y-3">
      <h3 id="source-new" className="text-sm font-medium text-foreground">
        打开新片源
      </h3>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
        className="drop-field flex items-center gap-2 py-2 pr-2 pl-3"
        data-drag={drag}
        data-ocid="source.new.dropzone"
        onDragOver={(e) => {
          e.preventDefault();
          setDrag(true);
        }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDrag(false);
          const f = e.dataTransfer.files?.[0];
          if (f && !loading) pickVideo(f);
        }}
      >
        {file ? (
          <div className="flex min-w-0 flex-1 items-center gap-2 text-sm">
            <span className="truncate text-foreground">{file.name}</span>
            <span className="shrink-0 text-xs text-muted-foreground">
              {formatSize(file.size)}
            </span>
            <button
              type="button"
              disabled={loading}
              onClick={() => setFile(null)}
              data-ocid="source.new.file.delete_button"
              className="shrink-0 rounded px-1 text-xs text-muted-foreground transition-smooth hover:text-foreground"
            >
              移除
            </button>
          </div>
        ) : (
          <input
            value={text}
            disabled={loading}
            onChange={(e) => {
              setText(e.target.value);
              setError(null);
              if (probeResult) setProbeResult(null);
            }}
            placeholder="拖入视频，或粘贴本地路径 / Bilibili / YouTube 链接"
            aria-label="视频路径或链接"
            aria-invalid={!!error || undefined}
            autoComplete="off"
            spellCheck={false}
            data-ocid="source.new.input"
            className="h-9 min-w-0 flex-1 bg-transparent font-mono text-sm text-foreground placeholder:font-body placeholder:text-muted-foreground focus:outline-none"
          />
        )}
        {hint && (
          <span
            className="shrink-0 text-xs text-muted-foreground"
            data-ocid="source.new.kind"
          >
            {hint}
          </span>
        )}
        {!file && (
          <FilePick
            label="选择文件"
            ariaLabel="视频文件"
            accept={VIDEO_ACCEPT}
            onFile={pickVideo}
            disabled={loading}
            ocid="source.new.upload_button"
          />
        )}
        <PrimaryButton
          type="submit"
          loading={loading}
          disabled={kind === "empty"}
          ocid="source.new.submit_button"
        >
          {isLink ? "解析" : "载入"}
        </PrimaryButton>
      </form>
      {error && <ErrorLine ocid="source.new.error_state">{error}</ErrorLine>}

      {/* Multi-P / Collection Episode Picker for Bilibili & YouTube */}
      {probeResult && probeResult.episodes.length > 1 && (
        <div
          className="rounded-lg border bg-background/60 p-3.5 space-y-2.5 animate-fade-in"
          data-ocid="source.url.collection_picker"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="min-w-0 flex-1">
              <div className="truncate text-xs font-medium text-foreground">
                {probeResult.collection_title}
              </div>
              <div className="text-[11px] text-muted-foreground">
                共 {probeResult.episodes.length} 集 · 已勾选{" "}
                {checkedIndices.length} 集（支持单集载入或全选批量导入）
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={loading}
                data-ocid="source.url.select_all.button"
                onClick={() => {
                  if (checkedIndices.length === probeResult.episodes.length) {
                    setCheckedIndices([selectedEpIndex]);
                  } else {
                    setCheckedIndices(
                      probeResult.episodes.map((_, idx) => idx),
                    );
                  }
                }}
                className="h-7 shrink-0 rounded border px-2.5 text-xs text-foreground transition-smooth hover:bg-secondary disabled:opacity-50"
              >
                {checkedIndices.length === probeResult.episodes.length
                  ? "仅选当前集"
                  : `全选（${probeResult.episodes.length} 集）`}
              </button>

              {probeResult.episodes.length > 6 && (
                <div className="relative w-40">
                  <Search className="pointer-events-none absolute left-2 top-1/2 size-3 -translate-y-1/2 text-muted-foreground" />
                  <input
                    type="text"
                    value={epFilter}
                    onChange={(e) => setEpFilter(e.target.value)}
                    placeholder="搜集数或标题"
                    className="h-7 w-full rounded border bg-background pl-6 pr-2 text-xs text-foreground placeholder:text-muted-foreground/60 focus:border-ring/70 focus:outline-none"
                  />
                </div>
              )}
            </div>
          </div>

          <div className="max-h-48 space-y-1 overflow-y-auto scrollbar-thin pr-1">
            {filteredProbeEpisodes.map(({ ep, idx }) => {
              const isChecked = checkedIndices.includes(idx);
              const isPrimary = idx === selectedEpIndex;
              return (
                <div
                  key={ep.item_key}
                  onClick={() => {
                    setSelectedEpIndex(idx);
                    if (checkedIndices.length <= 1) {
                      setCheckedIndices([idx]);
                    } else if (!checkedIndices.includes(idx)) {
                      setCheckedIndices((prev) =>
                        [...prev, idx].sort((a, b) => a - b),
                      );
                    }
                  }}
                  onDoubleClick={() =>
                    void loadSelectedOnlineEpisode(
                      ep,
                      probeResult.collection_title,
                      lang === "auto" ? null : lang,
                    )
                  }
                  className={cn(
                    "flex w-full cursor-pointer items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition-smooth",
                    isPrimary
                      ? "bg-primary/12 text-foreground"
                      : isChecked
                        ? "bg-secondary/50 text-foreground"
                        : "text-foreground/85 hover:bg-secondary/60",
                  )}
                >
                  <span className="flex min-w-0 items-center gap-2">
                    <button
                      type="button"
                      aria-label={`勾选第 ${ep.index} 集`}
                      aria-pressed={isChecked}
                      onClick={(e) => {
                        e.stopPropagation();
                        toggleEpisodeChecked(idx);
                      }}
                      className={cn(
                        "grid size-4 shrink-0 place-items-center rounded border transition-smooth",
                        isChecked
                          ? "border-primary bg-primary text-primary-foreground"
                          : "border-muted-foreground/40 bg-background hover:border-foreground",
                      )}
                    >
                      {isChecked && <Check className="size-3 stroke-[2.5]" />}
                    </button>
                    <span className="w-7 shrink-0 font-mono text-[11px] text-muted-foreground">
                      P{ep.index}
                    </span>
                    <span className="truncate">{ep.title}</span>
                  </span>
                  <span className="flex shrink-0 items-center gap-2 font-mono text-[11px] text-muted-foreground">
                    {ep.cached && (
                      <CircleCheck
                        className="size-3.5 text-primary"
                        aria-label="已缓存"
                      />
                    )}
                    {ep.duration_sec > 0 && (
                      <span>{formatDuration(ep.duration_sec)}</span>
                    )}
                  </span>
                </div>
              );
            })}
          </div>

          <div className="flex items-center justify-between gap-2 pt-1">
            <span className="truncate text-[11px] text-muted-foreground">
              {checkedIndices.length > 1
                ? "将立即打开首集播放，并在后台依次归档其余剧集"
                : (probeResult.warnings[0] ?? "双击集数或点击右侧按钮即可载入")}
            </span>
            <PrimaryButton
              type="button"
              loading={loading}
              ocid="source.url.load_episode.button"
              onClick={() => {
                const effective = lang === "auto" ? null : lang;
                if (checkedIndices.length > 1) {
                  void loadSelectedOnlineBatch(
                    checkedIndices,
                    probeResult,
                    effective,
                  );
                  return;
                }
                const targetIdx = checkedIndices[0] ?? selectedEpIndex;
                const chosen = probeResult.episodes[targetIdx];
                if (chosen) {
                  void loadSelectedOnlineEpisode(
                    chosen,
                    probeResult.collection_title,
                    effective,
                  );
                }
              }}
            >
              {checkedIndices.length > 1
                ? `导入所选（${checkedIndices.length} 集）`
                : "载入本集"}
            </PrimaryButton>
          </div>
        </div>
      )}

      <Disclosure label="更多选项" ocid="source.more.toggle">
        <div className="space-y-4 pl-1">
          {!isLink && (
            <div>
              <p className="mb-2 text-xs text-muted-foreground">外挂字幕</p>
              {activeSubChipName ? (
                <div className="max-w-md">
                  <FileChip
                    name={activeSubChipName}
                    meta={extOf(activeSubChipName).toUpperCase()}
                    onRemove={clearSub}
                    disabled={loading}
                    ocid="source.new.subtitle"
                  />
                </div>
              ) : (
                <div className="flex max-w-md items-center gap-2">
                  <TextField
                    value={subPathDraft}
                    onChange={(v) => {
                      setSubPathDraft(v);
                      setSubError(null);
                    }}
                    placeholder="字幕路径，如 F:\剧库\EP22.ja.srt"
                    ariaLabel="字幕路径"
                    invalid={!!subError}
                    disabled={loading}
                    ocid="source.new.subtitle_path.input"
                  />
                  {subPathDraft.trim() ? (
                    <button
                      type="button"
                      onClick={() => confirmSubPath(subPathDraft)}
                      data-ocid="source.new.subtitle_path.confirm_button"
                      className="h-8 shrink-0 rounded-md px-2.5 text-xs text-foreground transition-smooth hover:bg-muted"
                    >
                      添加
                    </button>
                  ) : (
                    <FilePick
                      label="选择文件"
                      ariaLabel="字幕文件"
                      accept={SUB_ACCEPT}
                      onFile={pickSubFile}
                      disabled={loading}
                      ocid="source.new.subtitle.upload_button"
                    />
                  )}
                </div>
              )}
              {subError && (
                <div className="mt-2">
                  <ErrorLine ocid="source.new.subtitle.error_state">
                    {subError}
                  </ErrorLine>
                </div>
              )}
            </div>
          )}
          <div>
            <p className="mb-2 text-xs text-muted-foreground">语言</p>
            <Segmented
              label="语言"
              value={lang}
              onChange={setLang}
              disabled={loading}
              ocidPrefix="source.new.lang"
              options={[
                { value: "auto", label: "自动识别" },
                { value: "ja", label: "日语" },
                { value: "en", label: "英语" },
              ]}
            />
          </div>
        </div>
      </Disclosure>
    </section>
  );
}
