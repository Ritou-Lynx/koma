import type { Cue } from "@/types/echo";

export function formatTime(seconds: number): string {
  const safe = Math.max(0, Number.isFinite(seconds) ? seconds : 0);
  const hours = Math.floor(safe / 3600);
  const rem = safe - hours * 3600;
  const mins = Math.floor(rem / 60);
  const secs = rem - mins * 60;
  if (hours > 0) {
    return `${hours}:${String(mins).padStart(2, "0")}:${secs.toFixed(2).padStart(5, "0")}`;
  }
  return `${String(mins).padStart(2, "0")}:${secs.toFixed(2).padStart(5, "0")}`;
}

export function formatMs(ms: number): string {
  return formatTime(ms / 1000);
}

export function formatSignedMs(ms: number): string {
  const sign = ms >= 0 ? "+" : "−";
  const absSec = Math.abs(ms) / 1000;
  if (Math.abs(ms) < 1000) {
    return `${sign}${Math.round(Math.abs(ms))}ms`;
  }
  return `${sign}${absSec.toFixed(2)}s`;
}

/**
 * Returns index of the cue whose start_ms <= timeSec * 1000;
 * between cues keeps the most recently started cue.
 */
export function cueIndexAt(cues: Cue[], timeSec: number): number {
  if (cues.length === 0) return -1;
  const timeMs = timeSec * 1000 + 1;
  let idx = -1;
  for (let i = 0; i < cues.length; i++) {
    if (cues[i].start_ms <= timeMs) {
      idx = i;
    } else {
      break;
    }
  }
  return idx;
}

/** Clamp helper */
export function clamp(val: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, val));
}

/** Compute auto-pause silent shadowing window duration in seconds: clamp(cueDuration * 1.2, 2.0s, 6.0s) */
export function computeAutoPauseWindowSec(cue: Cue, rate = 1): number {
  const cueDurSec = Math.max(0.5, (cue.end_ms - cue.start_ms) / 1000 / Math.max(0.5, rate));
  return clamp(cueDurSec * 1.2, 2.0, 6.0);
}
