import { echoApi } from "@/lib/api";
import {
  SUB_ACCEPT,
  SUB_EXT,
  VIDEO_EXT,
  baseName,
  detectInput,
  extOf,
  stripQuotes,
} from "@/lib/source";
import { useSession } from "@/store/useSession";
import type { Language, TranscribeResponse } from "@/types/echo";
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

export function RecognizeStep({ onDone }: { onDone: () => void }) {
  const sessionId = useSession((s) => s.sessionId);
  const localVideoPath = useSession((s) => s.localVideoPath);
  const title = useSession((s) => s.title);
  const episode = useSession((s) => s.episode);

  const hasCurrentVideo = Boolean(sessionId || localVideoPath);
  const currentName =
    episode && !title.includes(episode) ? `${title} · ${episode}` : title;

  const [changing, setChanging] = useState(!hasCurrentVideo);
  const [path, setPath] = useState("");
  const [lang, setLang] = useState<Language | null>(null);

  const [refFile, setRefFile] = useState<File | null>(null);
  const [refPathConfirmed, setRefPathConfirmed] = useState<string | null>(null);
  const [refPathDraft, setRefPathDraft] = useState("");
  const [refError, setRefError] = useState<string | null>(null);

  const [busy, setBusy] = useState(false);
  const [stageIdx, setStageIdx] = useState(0);
  const [progress, setProgress] = useState(0);
  const [liveDetail, setLiveDetail] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [result, setResult] = useState<TranscribeResponse | null>(null);

  const cleanVideoPath = stripQuotes(path);
  const pathOk =
    detectInput(cleanVideoPath) === "path" &&
    VIDEO_EXT.includes(extOf(cleanVideoPath));
  const targetOk = (!changing && hasCurrentVideo) || pathOk;
  const hasRef = Boolean(refFile || refPathConfirmed);

  useEffect(() => {
    if (!busy) {
      setLiveDetail("");
      return;
    }
    const stagesCount = hasRef ? 3 : 2;
    let cancelled = false;
    const poll = async () => {
      try {
        const st = await echoApi.getTranscribeProgress();
        if (cancelled || !st.active) return;
        const p = Math.max(0.05, Math.min(0.98, st.progress || 0.08));
        setProgress(p);
        setStageIdx(
          p < 0.12 ? 0 : Math.min(stagesCount - 1, p > 0.94 ? stagesCount - 1 : 1),
        );
        if (st.detail) setLiveDetail(st.detail);
      } catch {
        // ignore transient poll error
      }
    };
    const timer = window.setInterval(() => void poll(), 900);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [busy, hasRef]);

  const touch = () => {
    setErrorMsg(null);
    setResult(null);
  };

  const addRefFile = (f: File) => {
    if (!SUB_EXT.includes(extOf(f.name))) {
      setRefError("参考字幕仅支持 .srt .ass .ssa .vtt .lrc");
      return;
    }
    setRefError(null);
    setRefFile(f);
    setRefPathConfirmed(null);
    setRefPathDraft("");
    touch();
  };

  const addRefPath = (raw: string) => {
    const clean = stripQuotes(raw);
    if (!SUB_EXT.includes(extOf(clean))) {
      setRefError("参考字幕仅支持 .srt .ass .ssa .vtt .lrc");
      return;
    }
    setRefError(null);
    setRefFile(null);
    setRefPathConfirmed(clean);
    setRefPathDraft("");
    touch();
  };

  const clearRef = () => {
    setRefFile(null);
    setRefPathConfirmed(null);
    setRefPathDraft("");
    setRefError(null);
    touch();
  };

  const start = async () => {
    if (!targetOk || !lang || busy) return;
    const startedAt = performance.now();
    setErrorMsg(null);
    setResult(null);
    setStageIdx(0);
    setProgress(0.06);
    setBusy(true);

    try {
      const targetVideoPath = changing ? cleanVideoPath : localVideoPath;
      let referenceSubtitlePath = refPathConfirmed;

      if (refFile && !referenceSubtitlePath) {
        const up = await echoApi.uploadSubtitle({
          file: refFile,
          session_id: changing ? null : sessionId,
          video_path: targetVideoPath,
          language: lang,
          auto_align: false,
        });
        referenceSubtitlePath = up.subtitle_path ?? up.path ?? null;
      }

      const res = await echoApi.transcribeSubtitle({
        session_id: changing ? null : sessionId,
        video_path: targetVideoPath,
        language: lang,
        reference_subtitle_path: referenceSubtitlePath,
      });
      setProgress(1);
      setResult(res);
    } catch (err) {
      // Ensure at least 400ms visual progress transition so fast errors never look like a dead click
      const elapsed = performance.now() - startedAt;
      if (elapsed < 400) {
        await new Promise((r) => window.setTimeout(r, 400 - elapsed));
      }
      setErrorMsg(
        err instanceof Error ? err.message : "识别失败：无法读取该视频的音轨",
      );
    } finally {
      setBusy(false);
    }
  };

  const load = async () => {
    if (!result) return;
    if (changing && cleanVideoPath) {
      try {
        const detail = await echoApi.getSession(result.session_id);
        useSession.getState().applySessionDetail(detail, {
          videoPath: cleanVideoPath,
        });
        void useSession.getState().refreshCatalog();
      } catch {
        useSession.getState().applyCacheData(result.data, {
          sessionId: result.session_id,
          cachePath: result.cache_path ?? null,
        });
      }
    } else {
      useSession.getState().applyCacheData(result.data, {
        sessionId: result.session_id || sessionId,
        cachePath: result.cache_path ?? null,
      });
    }
    toast.success(`已载入 ${result.cue_count} 句字幕`);
    onDone();
  };

  const activeRefName = refFile
    ? refFile.name
    : refPathConfirmed
      ? baseName(refPathConfirmed)
      : null;

  return (
    <div className="space-y-7">
      <section>
        <FieldLabel>识别对象</FieldLabel>
        {changing ? (
          <div className="max-w-lg space-y-2">
            <div className="flex items-center gap-2">
              <TextField
                value={path}
                onChange={(v) => {
                  setPath(v);
                  touch();
                }}
                placeholder="本地视频路径，如 E:\剧库\樱兰高校男公关部\EP22.mp4"
                ariaLabel="视频路径"
                invalid={!!cleanVideoPath && !pathOk}
                disabled={busy}
                ocid="source.ai.video_path.input"
              />
              {hasCurrentVideo && (
                <GhostButton
                  ocid="source.ai.use_current.button"
                  disabled={busy}
                  onClick={() => {
                    setChanging(false);
                    touch();
                  }}
                >
                  用当前视频
                </GhostButton>
              )}
            </div>
            {cleanVideoPath && !pathOk && (
              <ErrorLine ocid="source.ai.video_path.error_state">
                请输入以 .mp4 .mkv .webm .mov 结尾的有效本地路径
              </ErrorLine>
            )}
          </div>
        ) : (
          <div className="flex max-w-lg items-center gap-2">
            <p
              className="min-w-0 flex-1 truncate text-sm text-foreground"
              data-ocid="source.ai.target"
            >
              {currentName}
            </p>
            <GhostButton
              ocid="source.ai.change.button"
              disabled={busy}
              onClick={() => {
                setChanging(true);
                touch();
              }}
            >
              更换
            </GhostButton>
          </div>
        )}
      </section>

      <section>
        <FieldLabel>原声语言</FieldLabel>
        <Segmented
          label="原声语言"
          value={lang}
          disabled={busy}
          onChange={(v) => {
            setLang(v);
            touch();
          }}
          ocidPrefix="source.ai.lang"
          options={[
            { value: "ja", label: "日语" },
            { value: "en", label: "英语" },
          ]}
        />
      </section>

      <section className="max-w-lg">
        <Disclosure label="参考字幕（可选）" ocid="source.ai.reference.toggle">
          {activeRefName ? (
            <FileChip
              name={activeRefName}
              meta={extOf(activeRefName).toUpperCase()}
              disabled={busy}
              onRemove={clearRef}
              ocid="source.ai.reference"
            />
          ) : (
            <div className="flex items-center gap-2">
              <TextField
                value={refPathDraft}
                onChange={(v) => {
                  setRefPathDraft(v);
                  setRefError(null);
                }}
                placeholder="参考字幕路径，可与视频错位"
                ariaLabel="参考字幕路径"
                invalid={!!refError}
                disabled={busy}
                ocid="source.ai.reference_path.input"
              />
              {refPathDraft.trim() ? (
                <GhostButton
                  ocid="source.ai.reference_path.confirm_button"
                  className="text-foreground"
                  onClick={() => addRefPath(refPathDraft)}
                >
                  添加
                </GhostButton>
              ) : (
                <FilePick
                  label="选择文件"
                  ariaLabel="参考字幕"
                  accept={SUB_ACCEPT}
                  disabled={busy}
                  onFile={addRefFile}
                  ocid="source.ai.reference.upload_button"
                />
              )}
            </div>
          )}
          {refError && (
            <div className="mt-2">
              <ErrorLine ocid="source.ai.reference.error_state">
                {refError}
              </ErrorLine>
            </div>
          )}
        </Disclosure>
      </section>

      <section className="space-y-4" aria-live="polite">
        {busy && (
          <div className="space-y-1.5">
            <StagedProgress
              stages={
                hasRef
                  ? ["提取音轨", "语音识别", "参考字幕校对"]
                  : ["提取音轨", "语音识别并写入缓存"]
              }
              stage={stageIdx}
              progress={progress}
              ocid="source.ai.loading_state"
            />
            {liveDetail && (
              <p className="font-mono text-[11px] text-muted-foreground tabular">
                {liveDetail}
              </p>
            )}
          </div>
        )}
        {errorMsg && (
          <div className="flex items-center gap-3">
            <ErrorLine ocid="source.ai.error_state">{errorMsg}</ErrorLine>
            <GhostButton
              ocid="source.ai.retry_button"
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
            data-ocid="source.ai.success_state"
          >
            <p className="text-sm text-foreground tabular">
              生成 {result.cue_count} 句字幕
              {result.corrections.length > 0
                ? ` · 校正 ${result.corrections.length} 处专有名词`
                : ""}
            </p>
            {result.corrections.length > 0 && (
              <Disclosure label="查看校正" ocid="source.ai.corrections.toggle">
                <ul className="space-y-2">
                  {result.corrections.map((c, i) => (
                    <li
                      key={`${c.to_text}-${i}`}
                      className="flex items-baseline gap-3 text-xs"
                      data-ocid={`source.ai.correction.item.${i + 1}`}
                    >
                      <span
                        className="text-muted-foreground line-through decoration-muted-foreground/40"
                        lang={lang ?? undefined}
                      >
                        {c.from_text}
                      </span>
                      <span className="text-muted-foreground" aria-hidden>
                        →
                      </span>
                      <span
                        className="font-display text-sm text-foreground"
                        lang={lang ?? undefined}
                      >
                        {c.to_text}
                      </span>
                      <span className="ml-auto text-muted-foreground">
                        {c.note}
                      </span>
                    </li>
                  ))}
                </ul>
              </Disclosure>
            )}
          </div>
        )}
        <div className="flex items-center justify-end gap-3">
          {!lang && !busy && !result && (
            <span className="text-xs text-muted-foreground">
              先选择原声语言
            </span>
          )}
          {result ? (
            <PrimaryButton
              ocid="source.ai.confirm_button"
              onClick={() => void load()}
            >
              载入字幕
            </PrimaryButton>
          ) : (
            <PrimaryButton
              ocid="source.ai.primary_button"
              loading={busy}
              disabled={!targetOk || !lang}
              onClick={() => void start()}
            >
              开始识别生成
            </PrimaryButton>
          )}
        </div>
      </section>
    </div>
  );
}

export { RecognizeStep as AISubtitleTab };
