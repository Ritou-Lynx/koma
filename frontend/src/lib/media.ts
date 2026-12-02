export interface YouTubePlayerBridge {
  getCurrentTime: () => number;
  getDuration: () => number;
  seekTo: (seconds: number, allowSeekAhead?: boolean) => void;
  playVideo: () => void;
  pauseVideo: () => void;
  setPlaybackRate: (rate: number) => void;
  destroy?: () => void;
}

/** Shared handle to the stage's native HTMLVideoElement or embedded YouTube player. */
export const media: {
  video: HTMLVideoElement | null;
  yt: YouTubePlayerBridge | null;
} = {
  video: null,
  yt: null,
};

export function isYouTubeMediaUrl(url: string | null | undefined): boolean {
  return Boolean(url && url.startsWith("youtube:"));
}

export function getActiveMediaTime(): number | null {
  if (media.video) return media.video.currentTime;
  if (media.yt) {
    try {
      const t = media.yt.getCurrentTime();
      return Number.isFinite(t) ? t : null;
    } catch {
      return null;
    }
  }
  return null;
}

export function pauseActiveMedia(): void {
  if (media.video) media.video.pause();
  if (media.yt) {
    try {
      media.yt.pauseVideo();
    } catch {
      // ignore
    }
  }
}

export function playActiveMedia(onError?: () => void): void {
  if (media.video) {
    media.video.play().catch(() => onError?.());
    return;
  }
  if (media.yt) {
    try {
      media.yt.playVideo();
    } catch {
      onError?.();
    }
  }
}

export function seekActiveMedia(seconds: number): void {
  if (media.video) {
    media.video.currentTime = seconds;
    return;
  }
  if (media.yt) {
    try {
      media.yt.seekTo(seconds, true);
    } catch {
      // ignore
    }
  }
}

export function setActiveMediaRate(rate: number): void {
  if (media.video) {
    media.video.playbackRate = rate;
  }
  if (media.yt) {
    try {
      media.yt.setPlaybackRate(rate);
    } catch {
      // ignore
    }
  }
}
