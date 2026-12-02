import { useSession } from "@/store/useSession";
import { useEffect } from "react";

function isTyping(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  const tag = el.tagName;
  return (
    tag === "INPUT" ||
    tag === "TEXTAREA" ||
    tag === "SELECT" ||
    el.isContentEditable
  );
}

export function focusAiInput() {
  useSession.setState((s) => ({
    aiOpen: true,
    aiFocusNonce: s.aiFocusNonce + 1,
  }));
}

export function useShortcuts() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e.target)) return;
      const s = useSession.getState();
      if (s.sourceOpen || s.notebookOpen || s.settingsOpen) return;

      const k = e.key;
      const map: Record<string, () => void> = {
        " ": () => s.togglePlay(),
        ArrowLeft: () => s.stepCue(-1),
        ArrowRight: () => s.stepCue(1),
        r: () => s.toggle("loop"),
        b: () => s.toggle("blind"),
        t: () => s.toggle("showTranslation"),
        f: () => s.toggle("furigana"),
        e: () => s.toggle("autoPause"),
        "/": () => focusAiInput(),
        "?": () => s.setOpen("shortcutsOpen", !s.shortcutsOpen),
      };

      const fn =
        map[k.length === 1 ? k.toLowerCase() : k] ??
        (k === "?" ? map["?"] : undefined);
      if (!fn) return;
      if (k === " " && e.target instanceof HTMLButtonElement) {
        e.target.blur();
      }
      e.preventDefault();
      fn();
    };

    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
