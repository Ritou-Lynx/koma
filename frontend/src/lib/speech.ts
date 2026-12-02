import type { Language } from "@/types/echo";

let activeAudio: HTMLAudioElement | null = null;
let activeAudioResolve: (() => void) | null = null;

function synth(): SpeechSynthesis | null {
  return typeof window !== "undefined" && "speechSynthesis" in window
    ? window.speechSynthesis
    : null;
}

export function langToBcp47(lang: Language | string): string {
  if (lang === "ja" || lang.startsWith("ja")) return "ja-JP";
  if (lang === "en" || lang.startsWith("en")) return "en-US";
  return lang;
}

function pickVoice(bcp47: string): SpeechSynthesisVoice | undefined {
  const voices = synth()?.getVoices() ?? [];
  const prefix = bcp47.slice(0, 2).toLowerCase();
  return (
    voices.find((v) => v.lang === bcp47) ??
    voices.find((v) => v.lang.replace("_", "-").toLowerCase().startsWith(prefix))
  );
}

export function speechAvailable(): boolean {
  return typeof Audio !== "undefined" || synth() !== null;
}

function fallbackSpeak(
  text: string,
  lang: Language | string,
  rate: number,
): Promise<void> {
  const s = synth();
  if (!s || !text.trim()) return Promise.resolve();
  const bcp47 = langToBcp47(lang);
  return new Promise((resolve) => {
    const u = new SpeechSynthesisUtterance(text);
    u.lang = bcp47;
    u.rate = Math.min(2, Math.max(0.5, rate * 0.95));
    const voice = pickVoice(bcp47);
    if (voice) u.voice = voice;
    u.onend = () => resolve();
    u.onerror = () => resolve();
    s.speak(u);
  });
}

/** Speak text via backend neural TTS first, falling back to browser SpeechSynthesis if unavailable. */
export function speak(
  text: string,
  lang: Language | string,
  rate = 1,
): Promise<void> {
  const trimmed = text.trim();
  if (!trimmed) return Promise.resolve();

  stopSpeech();

  const langCode = lang.startsWith("en") ? "en" : "ja";

  if (typeof Audio !== "undefined") {
    return new Promise((resolve) => {
      const url = `/api/tts?text=${encodeURIComponent(trimmed)}&lang=${langCode}&rate=${rate}`;
      const audio = new Audio(url);
      audio.preload = "auto";
      activeAudio = audio;
      let settled = false;

      const finish = () => {
        if (settled) return;
        settled = true;
        if (activeAudio === audio) {
          activeAudio = null;
          activeAudioResolve = null;
        }
        resolve();
      };

      const fallback = () => {
        if (settled) return;
        if (activeAudio !== audio) {
          finish();
          return;
        }
        settled = true;
        activeAudio = null;
        activeAudioResolve = null;
        void fallbackSpeak(trimmed, lang, rate).then(resolve);
      };

      activeAudioResolve = finish;
      audio.addEventListener("ended", finish, { once: true });
      audio.addEventListener("error", fallback, { once: true });
      audio.addEventListener(
        "canplaythrough",
        () => {
          if (settled || activeAudio !== audio) return;
          if (audio.paused) {
            void audio.play().catch(fallback);
          }
        },
        { once: true },
      );

      void audio.play().catch(fallback);
    });
  }

  return fallbackSpeak(trimmed, lang, rate);
}

export function stopSpeech(): void {
  if (activeAudio) {
    try {
      activeAudio.pause();
      activeAudio.removeAttribute("src");
      activeAudio.load();
    } catch {
      // ignore cleanup errors
    }
    activeAudio = null;
  }
  if (activeAudioResolve) {
    const res = activeAudioResolve;
    activeAudioResolve = null;
    res();
  }
  synth()?.cancel();
}
