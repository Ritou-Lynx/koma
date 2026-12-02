import type { Language } from "@/types/echo";

export const VIDEO_EXT = ["mp4", "mkv", "webm", "mov", "m4v"];
export const SUB_EXT = ["srt", "ass", "ssa", "vtt", "lrc"];
export const VIDEO_ACCEPT =
  ".mp4,.mkv,.webm,.mov,video/mp4,video/webm,video/x-matroska,video/quicktime";
export const SUB_ACCEPT = ".srt,.ass,.ssa,.vtt,.lrc";

export const LANG_LABEL: Record<Language, string> = {
  ja: "日语",
  en: "英语",
};

export function stripQuotes(raw: string): string {
  return raw.trim().replace(/^["']|["']$/g, "");
}

export function extOf(name: string): string {
  const clean = stripQuotes(name);
  const i = clean.lastIndexOf(".");
  return i < 0 ? "" : clean.slice(i + 1).toLowerCase();
}

export function baseName(path: string): string {
  const clean = stripQuotes(path);
  const parts = clean.split(/[\\/]/);
  return parts[parts.length - 1] || clean;
}

/** 1450 → "24:10"; over an hour → "1:02:05". */
export function formatDuration(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = String(s % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${r}` : `${m}:${r}`;
}

export function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 MB";
  const gb = bytes / 1024 ** 3;
  if (gb >= 1) return `${gb.toFixed(1)} GB`;
  const mb = bytes / 1024 ** 2;
  if (mb >= 1) return `${Math.round(mb)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

export const formatBytes = formatSize;

/** 1200 → "+1.2 秒". */
export function formatOffset(ms: number): string {
  const sign = ms > 0 ? "+" : ms < 0 ? "−" : "±";
  return `${sign}${(Math.abs(ms) / 1000).toFixed(1)} 秒`;
}

/** 12.4 → "00:12.4". */
export function formatStamp(sec: number): string {
  const s = Math.max(0, sec);
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${(s - m * 60).toFixed(1).padStart(4, "0")}`;
}

/** Returns the inferred language for a supported video link, or null. */
export function matchVideoUrl(raw: string): Language | null {
  const url = stripQuotes(raw);
  const bili =
    /^(https?:\/\/)?(www\.|m\.)?(bilibili\.com\/(video\/(BV[0-9A-Za-z]{10}|av\d+)|bangumi\/play\/(ep|ss)\d+)|b23\.tv\/[0-9A-Za-z]+)/i;
  const yt =
    /^(https?:\/\/)?(www\.|m\.)?(youtube\.com\/(watch\?(.*&)?v=|shorts\/|embed\/)[\w-]{6,}|youtu\.be\/[\w-]{6,})/i;
  if (bili.test(url)) return "ja";
  if (yt.test(url)) return "en";
  return null;
}

export type InputKind = "empty" | "path" | "link" | "unknown";

export function detectInput(raw: string): InputKind {
  const v = stripQuotes(raw);
  if (!v) return "empty";
  if (
    /^https?:\/\//i.test(v) ||
    /^(www\.|m\.)?(bilibili\.com|b23\.tv|youtube\.com|youtu\.be)\//i.test(v)
  ) {
    return "link";
  }
  if (/^(\/|~\/|\.{1,2}[\\/]|[A-Za-z]:[\\/]|\\\\)/.test(v)) {
    return "path";
  }
  return "unknown";
}

/** Lightweight client-side scan of a subtitle file: detected cue count. */
export async function countCues(file: File): Promise<number> {
  const format = extOf(file.name);
  const text = await file.text();
  if (format === "ass" || format === "ssa") {
    return [...text.matchAll(/^Dialogue:/gm)].length;
  }
  if (format === "lrc") {
    return [...text.matchAll(/^\[\d{1,2}:\d{2}(?:[.:]\d{1,3})?\]/gm)].length;
  }
  return [...text.matchAll(/(\d{1,2}:)?\d{2}:\d{2}[.,]\d{2,3}\s*-->/g)].length;
}
