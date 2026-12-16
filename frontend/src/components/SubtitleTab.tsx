import { Switch } from "@/components/ui/switch";
import { echoApi } from "@/lib/api";
import {
  SUB_ACCEPT,
  SUB_EXT,
  baseName,
  countCues,
  extOf,
  formatOffset,
  formatStamp,
  stripQuotes,
} from "@/lib/source";
import { useSession } from "@/store/useSession";
import type { AlignSubtitleResponse, SubtitleTrackInfo } from "@/types/echo";
import { Minus, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { StagedProgress } from "./StagedProgress";
import {
  Disclosure,
  ErrorLine,
  FieldLabel,
  FileChip,
  FilePick,
  GhostButton,
  PrimaryButton,
  Segmented,
  TextField,
} from "./source/parts";

type Src = "file" | "path" | "track";
interface PickedFile {
  rawFile: File;
  name: string;
  format: string;
  cues: number;
}

const STEP_BTN =
  "size-8 grid place-items-center rounded-md text-muted-foreground transition-smooth hover:bg-muted hover:text-foreground disabled:opacity-45";

export function SubtitleStep({ onDone }: { onDone: () => void }) {
  const sessionId = useSession((s) => s.sessionId);
  const localVideoPath = useSession((s) => s.localVideoPath);
  const localSubtitlePath = useSession((s) => s.localSubtitlePath);
  const currentLang = useSession((s) => s.data.language);

  const [tracks, setTracks] = useState<SubtitleTrackInfo[]>([]);
  const [src, setSrc] = useState<Src>("file");
  const [file, setFile] = useState<PickedFile | null>(null);
  const [uploadedSubPath, setUploadedSubPath] = useState<string | null>(null);
  const [path, setPath] = useState(localSubtitlePath ?? "");
  const [trackIndex, setTrackIndex] = useState<number | null>(null);
  const [pickError, setPickError] = useState<string | null>(null);

  const [auto, setAuto] = useState(true);
  const [manual, setManual] = useState(0);

  const [busy, setBusy] = useState(false);
  const [stageIdx, setStageIdx] = useState(0);
  const [progress, setProgress] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [result, setResult] = useState<AlignSubtitleResponse | null>(null);

  // Probe embedded subtitle tracks for the current video
  useEffect(() => {
    if (!sessionId && !localVideoPath) return;
    let cancelled = false;
    echoApi
      .getSubtitleTracks({
        session_id: sessionId,
        video_path: localVideoPath,
      })
      .then((list) => {
        if (!cancelled) setTracks(list);
      })
      .catch(() => {
        if (!cancelled) setTracks([]);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId, localVideoPath]);

  // Smooth staged progress animation while backend runs alignment
  useEffect(() => {
    if (!busy) return;
    const stagesCount = auto ? 3 : 1;
    const started = performance.now();
    const timer = window.setInterval(() => {
      const elapsed = (performance.now() - started) / 1000;
      const p = Math.min(0.92, 1 - Math.exp(-elapsed / 1.8));
      setProgress(p);
      setStageIdx(Math.min(stagesCount - 1, Math.floor(p * stagesCount)));
    }, 80);
    return () => window.clearInterval(timer);
  }, [busy, auto]);

  const cleanPath = stripQuotes(path);
  const pathOk = SUB_EXT.includes(extOf(cleanPath));
  const selectedTrack = tracks.find((t) => t.stream_index === trackIndex);

  const hasPicked =
    src === "file"
      ? Boolean(file)
      : src === "path"
        ? pathOk
        : Boolean(selectedTrack);

  const touch = () => {
    setErrorMsg(null);
    setResult(null);
  };

  const onFile = async (f: File) => {
    touch();
    if (!SUB_EXT.includes(extOf(f.name))) {
      setPickError("字幕仅支持 .srt .ass .ssa .vtt .lrc");
      return;
    }
    const cues = await countCues(f);
    if (cues === 0) {
      setPickError("没有识别到字幕条目，请检查时间轴格式");
      return;
    }
    setPickError(null);
    setUploadedSubPath(null);
    setFile({
      rawFile: f,
      name: f.name,
      format: extOf(f.name).toUpperCase(),
      cues,
    });
  };

  const start = async () => {
    if (!hasPicked || busy) return;
    setErrorMsg(null);
    setResult(null);
    setStageIdx(0);
    setProgress(0.06);
    setBusy(true);

    try {
      let effectiveSubPath: string | null =
        src === "path" ? cleanPath : src === "file" ? uploadedSubPath : null;

      if (src === "file" && file && !effectiveSubPath) {
        const upRes = await echoApi.uploadSubtitle({
          file: file.rawFile,
          session_id: sessionId,
          video_path: localVideoPath,
          language: currentLang,
          auto_align: auto,
          manual_offset_ms: manual,
        });

        if (upRes.data && Array.isArray(upRes.data.cues)) {
          setProgress(1);
          setResult({
            session_id: upRes.session_id ?? sessionId ?? "",
            time_offset_ms: upRes.time_offset_ms ?? manual,
            aligned_cues: upRes.aligned_cues ?? upRes.data.cues.length,
            total_cues: upRes.total_cues ?? upRes.data.cues.length,
            confidence: upRes.confidence ?? 0.96,
            method: upRes.method ?? (auto ? "ffsubsync" : "manual"),
            preview_pairs: upRes.preview_pairs ?? [],
            cache_path: upRes.cache_path ?? null,
            data: upRes.data,
          });
          return;
        }
        effectiveSubPath = upRes.subtitle_path ?? upRes.path ?? null;
        if (effectiveSubPath) setUploadedSubPath(effectiveSubPath);
      }

      const alignRes = await echoApi.alignSubtitle({
        session_id: sessionId,
        video_path: localVideoPath,
        subtitle_path: src === "track" ? null : effectiveSubPath,
        embedded_stream_index: src === "track" ? trackIndex : null,
        language: currentLang,
        auto_align: auto,
        manual_offset_ms: manual,
      });
      setProgress(1);
      setResult(alignRes);
    } catch (err) {
      setErrorMsg(
        err instanceof Error
          ? err.message
          : "校准失败：请确认已载入视频且字幕文件可读取",
      );
    } finally {
      setBusy(false);
    }
  };

  const apply = () => {
    if (!result) return;
    useSession.getState().applyCacheData(result.data, {
      sessionId: result.session_id || sessionId,
      cachePath: result.cache_path ?? null,
    });
    toast.success(`字幕已应用 · 偏移 ${formatOffset(result.time_offset_ms)}`, {
      duration: 3500,
    });
    onDone();
  };

  const confPct = result
    ? Math.round(
        result.confidence <= 1 ? result.confidence * 100 : result.confidence,
      )
    : 0;
  const summary = result
    ? auto && result.method !== "manual"
      ? `已对齐 ${result.aligned_cues} / ${result.total_cues} 句 · 偏移 ${formatOffset(result.time_offset_ms)} · 置信度 ${confPct}%`
      : `已平移 ${result.total_cues} 句 · 偏移 ${formatOffset(result.time_offset_ms)}`
    : "";

  return (
    <div className="space-y-7">
      <section>
        <FieldLabel>1 · 选择字幕来源</FieldLabel>
        <Segmented
          label="字幕来源"
          value={src}
          disabled={busy}
          onChange={(v) => {
            setSrc(v);
            setPickError(null);
            touch();
          }}
          ocidPrefix="source.subtitle.src"
          options={[
            { value: "file", label: "本地文件" },
            { value: "path", label: "字幕路径" },
            ...(tracks.length
              ? [{ value: "track" as const, label: "内封字幕" }]
              : []),
          ]}
        />
        <div className="mt-3 max-w-lg">
          {src === "file" &&
            (file ? (
              <FileChip
                name={file.name}
                meta={`${file.format} · ${file.cues} 句`}
                disabled={busy}
                onRemove={() => {
                  setFile(null);
                  setUploadedSubPath(null);
                  touch();
                }}
                ocid="source.subtitle.file"
              />
            ) : (
              <div className="drop-field flex items-center justify-between py-1.5 pr-1.5 pl-3 text-xs text-muted-foreground">
                .srt .ass .ssa .vtt .lrc
                <FilePick
                  label="选择字幕文件"
                  ariaLabel="字幕文件"
                  accept={SUB_ACCEPT}
                  onFile={(f) => void onFile(f)}
                  ocid="source.subtitle.upload_button"
                />
              </div>
            ))}

          {src === "path" && (
            <div className="space-y-2">
              <TextField
                value={path}
                onChange={(v) => {
                  setPath(v);
                  touch();
                }}
                placeholder="F:\剧库\樱兰高校男公关部\EP22.ja.srt"
                ariaLabel="字幕路径"
                invalid={!!cleanPath && !pathOk}
                disabled={busy}
                ocid="source.subtitle.path.input"
              />
              {pathOk ? (
                <p className="text-xs text-muted-foreground tabular">
                  {baseName(cleanPath)} · {extOf(cleanPath).toUpperCase()}
                </p>
              ) : (
                cleanPath && (
                  <ErrorLine ocid="source.subtitle.path.error_state">
                    字幕仅支持 .srt .ass .ssa .vtt .lrc
                  </ErrorLine>
                )
              )}
            </div>
          )}

          {src === "track" && (
            <ul className="space-y-0.5" aria-label="内封字幕轨道">
              {tracks.map((t, i) => {
                const active = trackIndex === t.stream_index;
                return (
                  <li key={t.stream_index}>
                    <button
                      type="button"
                      aria-pressed={active}
                      disabled={busy}
                      onClick={() => {
                        setTrackIndex(t.stream_index);
                        touch();
                      }}
                      data-ocid={`source.subtitle.track.item.${i + 1}`}
                      className={`source-row flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm ${
                        active
                          ? "source-row-active text-foreground"
                          : "text-muted-foreground"
                      }`}
                    >
                      <span
                        className={
                          active ? "now-dot" : "size-1.5 rounded-full bg-border"
                        }
                        aria-hidden
                      />
                      #{t.stream_index}
                      {t.title ? ` · ${t.title}` : ""}
                      {t.language ? ` · ${t.language}` : ""}
                      {t.codec ? ` · ${t.codec.toUpperCase()}` : ""}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}

          {pickError && (
            <div className="mt-2">
              <ErrorLine ocid="source.subtitle.error_state">
                {pickError}
              </ErrorLine>
            </div>
          )}
        </div>
      </section>

      <section>
        <FieldLabel>2 · 对齐方式</FieldLabel>
        <div className="flex w-fit items-center gap-3 text-sm text-foreground">
          <Switch
            id="source-auto-align"
            checked={auto}
            disabled={busy}
            onCheckedChange={(v) => {
              setAuto(v);
              touch();
            }}
            data-ocid="source.subtitle.auto.switch"
          />
          <label htmlFor="source-auto-align" className="cursor-pointer">
            声纹自动对齐
          </label>
        </div>
        <div className="mt-3">
          <Disclosure label="手动调整" ocid="source.subtitle.manual.toggle">
            <div className="flex items-center gap-1">
              <button
                type="button"
                className={STEP_BTN}
                disabled={busy}
                aria-label="减少 100 毫秒"
                data-ocid="source.subtitle.offset_minus.button"
                onClick={() => {
                  setManual((m) => m - 100);
                  touch();
                }}
              >
                <Minus className="size-3.5" />
              </button>
              <input
                type="number"
                step={100}
                value={manual}
                disabled={busy}
                aria-label="手动偏移（毫秒）"
                data-ocid="source.subtitle.offset.input"
                onChange={(e) => {
                  setManual(Math.round(Number(e.target.value) || 0));
                  touch();
                }}
                className="h-8 w-24 rounded-md border border-input bg-transparent px-2 text-center font-mono text-xs text-foreground tabular focus:border-primary focus:outline-none"
              />
              <button
                type="button"
                className={STEP_BTN}
                disabled={busy}
                aria-label="增加 100 毫秒"
                data-ocid="source.subtitle.offset_plus.button"
                onClick={() => {
                  setManual((m) => m + 100);
                  touch();
                }}
              >
                <Plus className="size-3.5" />
              </button>
              <span className="ml-2 text-xs text-muted-foreground">
                毫秒 · {formatOffset(manual)}
              </span>
            </div>
          </Disclosure>
        </div>
      </section>

      <section className="space-y-4" aria-live="polite">
        {busy && (
          <StagedProgress
            stages={
              auto ? ["提取音轨", "比对声纹", "对齐时间轴"] : ["平移时间轴"]
            }
            stage={stageIdx}
            progress={progress}
            ocid="source.subtitle.loading_state"
          />
        )}
        {errorMsg && (
          <div className="flex items-center gap-3">
            <ErrorLine ocid="source.subtitle.calibrate.error_state">
              {errorMsg}
            </ErrorLine>
            <GhostButton
              ocid="source.subtitle.retry_button"
              className="text-foreground"
              onClick={() => void start()}
            >
              重试
            </GhostButton>
          </div>
        )}
        {result && (
          <div
            className="space-y-3 animate-fade-in"
            data-ocid="source.subtitle.success_state"
          >
            <p className="text-sm text-foreground tabular">{summary}</p>
            {result.preview_pairs.length > 0 && (
              <Disclosure
                label="查看逐句对比"
                ocid="source.subtitle.compare.toggle"
              >
                <table className="w-full text-xs tabular">
                  <thead className="text-muted-foreground">
                    <tr>
                      <th className="w-10 py-1.5 text-left font-normal">#</th>
                      <th className="py-1.5 text-left font-normal">台词</th>
                      <th className="w-20 py-1.5 text-right font-normal">
                        校准前
                      </th>
                      <th className="w-20 py-1.5 text-right font-normal">
                        校准后
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.preview_pairs.map((p) => (
                      <tr key={p.index}>
                        <td className="py-1.5 text-muted-foreground">
                          {p.index + 1}
                        </td>
                        <td
                          className="max-w-[320px] truncate py-1.5 pr-4 font-display text-sm text-foreground"
                          lang={result.data.language}
                        >
                          {p.text}
                        </td>
                        <td className="py-1.5 text-right font-mono text-muted-foreground line-through decoration-muted-foreground/40">
                          {formatStamp(p.before_ms / 1000)}
                        </td>
                        <td className="py-1.5 text-right font-mono text-foreground">
                          {formatStamp(p.after_ms / 1000)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Disclosure>
            )}
          </div>
        )}

        <div className="flex justify-end gap-2">
          {result ? (
            <>
              <GhostButton
                ocid="source.subtitle.recalibrate_button"
                className="text-foreground"
                onClick={() => void start()}
              >
                重新校准
              </GhostButton>
              <PrimaryButton
                ocid="source.subtitle.confirm_button"
                onClick={apply}
              >
                应用
              </PrimaryButton>
            </>
          ) : (
            <PrimaryButton
              ocid="source.subtitle.primary_button"
              loading={busy}
              disabled={!hasPicked}
              onClick={() => void start()}
            >
              开始校准
            </PrimaryButton>
          )}
        </div>
      </section>
    </div>
  );
}

export { SubtitleStep as SubtitleTab };
