import { echoApi } from "@/lib/api";
import {
  getActiveMediaTime,
  pauseActiveMedia,
  playActiveMedia,
  seekActiveMedia,
  setActiveMediaRate,
} from "@/lib/media";
import { stopSpeech } from "@/lib/speech";
import { computeAutoPauseWindowSec, cueIndexAt } from "@/lib/time";
import { durationOf, sessionKeyOf, useSession } from "@/store/useSession";
import { useEffect, useRef } from "react";

const reportedCuesInRuntime = new Set<string>();

export function usePlaybackEngine() {
  const playing = useSession((s) => s.playing);
  const rate = useSession((s) => s.rate);
  const mediaUrl = useSession((s) => s.mediaUrl);
  const sessionId = useSession((s) => s.sessionId);
  const nonce = useSession((s) => s.speakNonce);
  const loopFlag = useSession((s) => s.loop);
  const autoPauseWindow = useSession((s) => s.autoPauseWindow);
  const activeIdx = useSession((s) => cueIndexAt(s.data.cues, s.currentTime));

  const lastPausedCueKeyRef = useRef<string | null>(null);
  const pinnedLoopPosRef = useRef<number | null>(null);
  const prevCuePosRef = useRef<number>(-1);
  const watchProgressRef = useRef<{
    cueKey: string | null;
    cueIndex: number;
    cueText: string;
    minRequiredSec: number;
    listenedSec: number;
  }>({
    cueKey: null,
    cueIndex: -1,
    cueText: "",
    minRequiredSec: 0.8,
    listenedSec: 0,
  });

  useEffect(() => {
    lastPausedCueKeyRef.current = null;
    pinnedLoopPosRef.current = null;
    prevCuePosRef.current = -1;
    watchProgressRef.current = {
      cueKey: null,
      cueIndex: -1,
      cueText: "",
      minRequiredSec: 0.8,
      listenedSec: 0,
    };
  }, [nonce, mediaUrl, sessionId]);

  useEffect(() => {
    if (!loopFlag) {
      pinnedLoopPosRef.current = null;
      return;
    }
    const s = useSession.getState();
    const pos = cueIndexAt(s.data.cues, s.currentTime);
    pinnedLoopPosRef.current = pos >= 0 ? pos : s.data.cues.length > 0 ? 0 : null;
  }, [loopFlag]);

  // Main timeline RAF loop while playing
  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let prev = performance.now();

    const loop = (now: number) => {
      const s = useSession.getState();
      const dt = (now - prev) / 1000;
      prev = now;

      let t = s.currentTime;
      const liveMediaTime = s.mediaUrl ? getActiveMediaTime() : null;
      if (liveMediaTime !== null) {
        t = liveMediaTime;
      } else {
        t += dt * s.rate;
      }

      const cues = s.data.cues;
      let idx = cueIndexAt(cues, t);

      // Pin active cue while single-sentence loop is enabled so back-to-back cues (end_ms == next.start_ms) never slip past!
      if (s.loop && cues.length > 0) {
        if (
          pinnedLoopPosRef.current === null ||
          pinnedLoopPosRef.current < 0 ||
          pinnedLoopPosRef.current >= cues.length
        ) {
          pinnedLoopPosRef.current = Math.max(0, idx);
        }
        idx = pinnedLoopPosRef.current;
      } else if (
        s.autoPause &&
        prevCuePosRef.current >= 0 &&
        prevCuePosRef.current < cues.length &&
        idx > prevCuePosRef.current
      ) {
        // Also prevent back-to-back cue boundary jump from skipping Auto-Pause on the outgoing cue
        const prevCue = cues[prevCuePosRef.current];
        const prevKey = `${sessionKeyOf(s)}:${prevCue.index}`;
        const prevEndSec = prevCue.end_ms / 1000;
        if (
          lastPausedCueKeyRef.current !== prevKey &&
          t >= prevEndSec - 0.025 &&
          t <= prevEndSec + 0.35
        ) {
          idx = prevCuePosRef.current;
        }
      }
      prevCuePosRef.current = idx;

      const cue = idx >= 0 ? cues[idx] : undefined;
      const dur = durationOf(s);

      if (s.stopAt !== null && t >= s.stopAt) {
        pauseActiveMedia();
        stopSpeech();
        useSession.setState({
          currentTime: s.stopAt,
          playing: false,
          stopAt: null,
        });
        return;
      }

      if (cue) {
        const cueEndSec = cue.end_ms / 1000;
        const cueKey = `${sessionKeyOf(s)}:${cue.index}`;
        const cueSpanSec = Math.max(0.3, (cue.end_ms - cue.start_ms) / 1000);

        // Track real playback dwell time inside each cue to log genuine cue_complete events
        const wp = watchProgressRef.current;
        if (wp.cueKey !== cueKey) {
          if (
            wp.cueKey &&
            wp.listenedSec >= wp.minRequiredSec &&
            !reportedCuesInRuntime.has(wp.cueKey)
          ) {
            reportedCuesInRuntime.add(wp.cueKey);
            echoApi.postStudyEvent({
              event_type: "cue_complete",
              session_id: s.sessionId,
              language: s.data.language,
              cue_text: wp.cueText,
              payload: { cue_index: wp.cueIndex },
            });
          }
          watchProgressRef.current = {
            cueKey,
            cueIndex: cue.index,
            cueText: cue.text,
            minRequiredSec: Math.min(0.8, cueSpanSec * 0.45),
            listenedSec: Math.min(dt, 0.25),
          };
        } else {
          wp.listenedSec += Math.min(dt, 0.25);
          if (
            t >= cueEndSec - 0.08 &&
            wp.listenedSec >= wp.minRequiredSec &&
            !reportedCuesInRuntime.has(cueKey)
          ) {
            reportedCuesInRuntime.add(cueKey);
            echoApi.postStudyEvent({
              event_type: "cue_complete",
              session_id: s.sessionId,
              language: s.data.language,
              cue_text: cue.text,
              payload: { cue_index: cue.index },
            });
          }
        }

        if (
          s.autoPause &&
          t >= cueEndSec - 0.015 &&
          t <= cueEndSec + 0.45 &&
          lastPausedCueKeyRef.current !== cueKey
        ) {
          lastPausedCueKeyRef.current = cueKey;
          pauseActiveMedia();
          stopSpeech();
          const windowDur = computeAutoPauseWindowSec(cue, s.rate);
          s.setTime(cueEndSec);
          s.enterAutoPauseWindow({
            cueKey,
            cueIndex: cue.index,
            startedAt: performance.now(),
            durationSec: windowDur,
            remainingSec: windowDur,
          });
          return;
        }

        if (s.loop && !s.autoPause && t >= cueEndSec - 0.025) {
          const startSec = cue.start_ms / 1000;
          if (s.mediaUrl) {
            seekActiveMedia(startSec);
          }
          useSession.setState({
            currentTime: startSec,
            positions: s.sessionId
              ? { ...s.positions, [s.sessionId]: startSec }
              : s.positions,
          });
          raf = requestAnimationFrame(loop);
          return;
        }
      }

      if (dur > 0 && t >= dur) {
        pauseActiveMedia();
        stopSpeech();
        useSession.setState({ currentTime: dur, playing: false });
        return;
      }

      s.setTime(t);
      raf = requestAnimationFrame(loop);
    };

    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [playing]);

  // Silent countdown timer for Auto-Pause window
  useEffect(() => {
    if (!autoPauseWindow) return;
    let raf = 0;
    const { startedAt, durationSec, cueKey } = autoPauseWindow;

    const tick = (now: number) => {
      const curr = useSession.getState().autoPauseWindow;
      if (!curr || curr.cueKey !== cueKey) return;
      const elapsed = (now - startedAt) / 1000;
      const rem = Math.max(0, durationSec - elapsed);
      if (rem <= 0) {
        const s = useSession.getState();
        if (s.loop) {
          lastPausedCueKeyRef.current = null;
        }
        s.clearAutoPauseWindow(true);
        return;
      }
      useSession.getState().updateAutoPauseRemaining(rem);
      raf = requestAnimationFrame(tick);
    };

    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [autoPauseWindow?.cueKey]);

  // Sync native HTML5 <video> or YouTube IFrame play/pause
  useEffect(() => {
    if (!mediaUrl) return;
    if (playing) {
      playActiveMedia(() => useSession.getState().setPlaying(false));
    } else {
      pauseActiveMedia();
    }
  }, [playing, mediaUrl]);

  // Sync native HTML5 <video> or YouTube IFrame seek position
  useEffect(() => {
    if (!mediaUrl || nonce < 0) return;
    const target = useSession.getState().currentTime;
    const curr = getActiveMediaTime();
    if (curr === null || Math.abs(curr - target) > 0.05) {
      seekActiveMedia(target);
    }
  }, [nonce, mediaUrl]);

  useEffect(() => {
    setActiveMediaRate(rate);
  }, [rate]);

  useEffect(() => {
    if (activeIdx >= 0) {
      useSession.getState().syncActiveCue(activeIdx);
    }
  }, [activeIdx]);

  useEffect(() => () => stopSpeech(), []);
}
