import type { Cue, SurgicalOp, WebSearchEvent } from "./echo";

export type SourceDialogTab =
  | "library"
  | "import"
  | "article"
  | "subtitle"
  | "recognize";

export interface AutoPauseWindow {
  cueKey: string;
  cueIndex: number;
  startedAt: number;
  durationSec: number;
  remainingSec: number;
}

export interface UIChatMessage {
  id: string;
  role: "user" | "ai";
  text: string;
  streaming?: boolean;
  offlineFallback?: boolean;
  search?: WebSearchEvent;
}

export interface PendingSurgicalPatch {
  sessionKey: string;
  cueIndex: number;
  ops: SurgicalOp[];
  selectedIds: string[];
  provider: string;
}

export interface CueUndoEntry {
  sessionId: string;
  cueIndex: number;
  previousCue: Cue;
}
