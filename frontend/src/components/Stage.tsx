import {
  type YouTubePlayerBridge,
  isYouTubeMediaUrl,
  media,
} from "@/lib/media";
import { cn } from "@/lib/utils";
import { useSession } from "@/store/useSession";
import { BookOpen, BookOpenText, FolderOpen, Pause, Play, TriangleAlert } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

interface YTGlobal {
  Player?: new (
    el: HTMLElement,
    opts: {
      videoId: string;
      playerVars?: Record<string, number | string>;
      events?: {
        onReady?: (ev: { target: YouTubePlayerBridge }) => void;
        onStateChange?: (ev: { data: number }) => void;
        onError?: () => void;
      };
    },
  ) => YouTubePlayerBridge;
}

let ytApiPromise: Promise<void> | null = null;

function ensureYouTubeIframeApi(): Promise<void> {
  const win = window as unknown as {
    YT?: YTGlobal;
    onYouTubeIframeAPIReady?: () => void;
  };
  if (win.YT?.Player) return Promise.resolve();
  if (ytApiPromise) return ytApiPromise;

  ytApiPromise = new Promise<void>((resolve, reject) => {
    const prev = win.onYouTubeIframeAPIReady;
    win.onYouTubeIframeAPIReady = () => {
      prev?.();
      resolve();
    };
    const script = document.createElement("script");
    script.src = "https://www.youtube.com/iframe_api";
    script.async = true;
    script.onerror = () => reject(new Error("无法加载 YouTube 播放器组件"));
    document.head.appendChild(script);
  });
  return ytApiPromise;
}

function YouTubeStageEmbed({ videoId }: { videoId: string }) {
  const hostRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    let instance: YouTubePlayerBridge | null = null;

    ensureYouTubeIframeApi()
      .then(() => {
        if (cancelled || !hostRef.current) return;
        const win = window as unknown as { YT?: YTGlobal };
        if (!win.YT?.Player) return;

        instance = new win.YT.Player(hostRef.current, {
          videoId,
          playerVars: {
            autoplay: 0,
            controls: 1,
            rel: 0,
            modestbranding: 1,
            iv_load_policy: 3,
            cc_load_policy: 0,
            playsinline: 1,
          },
          events: {
            onReady: (ev) => {
              if (cancelled) return;
              media.yt = ev.target;
              const dur = ev.target.getDuration?.() ?? 0;
              if (dur > 0) {
                useSession.getState().setVideoDuration(dur);
              }
              const s = useSession.getState();
              ev.target.setPlaybackRate(s.rate);
              if (s.currentTime > 0.5) {
                ev.target.seekTo(s.currentTime, true);
              }
            },
            onStateChange: (ev) => {
              // 1 = PLAYING, 2 = PAUSED, 0 = ENDED
              const s = useSession.getState();
              if (ev.data === 1 && !s.playing) {
                s.setPlaying(true);
              } else if (ev.data === 2 && s.playing && !s.autoPauseWindow) {
                s.setPlaying(false);
              } else if (ev.data === 0) {
                s.setPlaying(false);
              }
            },
            onError: () => {
              useSession
                .getState()
                .setVideoError(
                  "该 YouTube 视频限制了外部嵌入播放，可在安装 yt-dlp 后载入本地流。",
                );
            },
          },
        });
      })
      .catch(() => {
        if (!cancelled) {
          useSession
            .getState()
            .setVideoError("无法连接 YouTube，请检查当前网络环境。");
        }
      });

    return () => {
      cancelled = true;
      if (media.yt === instance) {
        media.yt = null;
      }
      try {
        instance?.destroy?.();
      } catch {
        // ignore
      }
    };
  }, [videoId]);

  return (
    <div className="absolute inset-0 size-full">
      <div ref={hostRef} className="size-full" />
    </div>
  );
}

export function Stage() {
  const mediaUrl = useSession((s) => s.mediaUrl);
  const hasCues = useSession((s) => s.data.cues.length > 0);
  const title = useSession((s) => s.title);
  const episode = useSession((s) => s.episode);
  const playing = useSession((s) => s.playing);
  const videoError = useSession((s) => s.videoError);
  const togglePlay = useSession((s) => s.togglePlay);
  const openSourceDialog = useSession((s) => s.openSourceDialog);
  const setOpen = useSession((s) => s.setOpen);

  const bindVideo = useCallback((el: HTMLVideoElement | null) => {
    media.video = el;
    if (el) {
      el.playbackRate = useSession.getState().rate;
    }
  }, []);

  const [videoReady, setVideoReady] = useState(false);
  useEffect(() => {
    setVideoReady(false);
  }, [mediaUrl]);

  const isYouTube = isYouTubeMediaUrl(mediaUrl);
  const youtubeId = isYouTube && mediaUrl ? mediaUrl.slice("youtube:".length) : "";
  const isEmpty = !mediaUrl && !hasCues;

  return (
    <div className="flex min-h-0 flex-1 items-center justify-center px-3 pt-2.5 dark:bg-stage">
      <div
        className="group relative h-full w-full overflow-hidden rounded-[calc(var(--panel-radius)*0.7)] bg-stage dark:rounded-sm"
        data-ocid="stage.canvas_target"
      >
        {isYouTube && youtubeId ? (
          <YouTubeStageEmbed key={youtubeId} videoId={youtubeId} />
        ) : mediaUrl ? (
          <video
            key={mediaUrl}
            ref={bindVideo}
            src={mediaUrl}
            className="absolute inset-0 size-full object-contain"
            playsInline
            preload="auto"
            onCanPlay={() => setVideoReady(true)}
            onLoadedData={() => setVideoReady(true)}
            onLoadedMetadata={(e) => {
              const v = e.currentTarget;
              if (v.videoWidth === 0 && v.duration > 0) {
                useSession
                  .getState()
                  .setVideoError(
                    "当前视频画面无法直接解码（可能为 HEVC 编码），建议安装 ffmpeg 自动转封装或转为 H.264 MP4。",
                  );
                return;
              }
              if (Number.isFinite(v.duration) && v.duration > 0) {
                useSession.getState().setVideoDuration(v.duration);
              }
              const savedTime = useSession.getState().currentTime;
              if (savedTime > 0 && Math.abs(v.currentTime - savedTime) > 0.2) {
                v.currentTime = savedTime;
              }
            }}
            onError={() =>
              useSession
                .getState()
                .setVideoError(
                  "无法解码或访问该视频流。若为在线链接可能已失效（台词与笔记仍可正常精读）。",
                )
            }
            onEnded={() => useSession.getState().setPlaying(false)}
          >
            <track kind="captions" />
          </video>
        ) : isEmpty ? (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 text-center">
            <div className="flex flex-wrap items-center justify-center gap-2.5">
              <button
                type="button"
                onClick={() => openSourceDialog("library")}
                className="inline-flex h-9 items-center gap-2 rounded-md bg-secondary px-4 text-xs text-foreground transition-smooth hover:bg-muted"
              >
                <FolderOpen className="size-4 text-primary" />
                <span>视频</span>
              </button>
              <button
                type="button"
                onClick={() => openSourceDialog("article")}
                className="inline-flex h-9 items-center gap-2 rounded-md bg-secondary px-4 text-xs text-foreground transition-smooth hover:bg-muted"
              >
                <BookOpenText className="size-4 text-primary" />
                <span>文章</span>
              </button>
              <button
                type="button"
                onClick={() => setOpen("grammarOpen", true)}
                className="inline-flex h-9 items-center gap-2 rounded-md bg-secondary px-4 text-xs text-foreground transition-smooth hover:bg-muted"
              >
                <BookOpen className="size-4 text-primary" />
                <span>语法</span>
              </button>
            </div>
          </div>
        ) : (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-1.5 px-6 text-center text-xs text-muted-foreground">
            <span>纯字幕精读模式（无本地视频画面）</span>
          </div>
        )}

        {mediaUrl && !isYouTube && !videoReady && !videoError && (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center gap-2 text-xs text-muted-foreground">
            <span className="size-5 animate-spin rounded-full border-2 border-current border-t-transparent" />
            <span>正在加载视频…</span>
          </div>
        )}

        {!isEmpty && !videoError && !isYouTube && mediaUrl && videoReady && (
          <button
            type="button"
            aria-label={playing ? "暂停" : "播放"}
            data-ocid="stage.play.toggle"
            onClick={togglePlay}
            className="absolute inset-0 flex items-center justify-center focus-visible:outline-none"
          >
            <span
              className={cn(
                "flex size-14 items-center justify-center rounded-full bg-background/75 text-foreground shadow-elevated transition-smooth",
                playing ? "opacity-0 group-hover:opacity-100" : "opacity-100",
              )}
            >
              {playing ? (
                <Pause className="size-5" />
              ) : (
                <Play className="ml-0.5 size-5" />
              )}
            </span>
          </button>
        )}

        {!isEmpty && !isYouTube && (
          <span className="pointer-events-none absolute left-3 top-2.5 font-mono text-[11px] text-foreground/65 opacity-0 transition-smooth group-hover:opacity-100">
            {episode && !title.includes(episode) ? `${title} · ${episode}` : title}
          </span>
        )}

        {videoError && (
          <div
            className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-stage px-10 text-center"
            data-ocid="stage.error_state"
          >
            <TriangleAlert className="size-5 text-warning" />
            <p className="max-w-sm text-sm text-foreground">{videoError}</p>
            <button
              type="button"
              data-ocid="stage.retry_button"
              onClick={() => openSourceDialog("library")}
              className="h-8 rounded-md bg-secondary px-3.5 text-xs text-foreground transition-smooth hover:bg-muted"
            >
              切换片源
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
