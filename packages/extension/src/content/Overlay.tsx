import { useCallback, useEffect, useRef, useState } from "react";

import {
  Icon,
  SessionRecorder,
  type ExtensionMessage,
  type RecorderState,
} from "@teachonce/shared";

import { PENDING_WORKFLOW_KEY } from "../config";

const IDLE: RecorderState = {
  status: "idle",
  eventCount: 0,
  phaseCount: 0,
  captureCount: 0,
  startedAt: null,
  countdownValue: 0,
  countdownLabel: "",
  phases: [],
  activePhaseId: null,
  workflowName: "Untitled task",
};

function fmtElapsed(startedAt: number | null): string {
  if (!startedAt) return "00:00";
  const s = Math.floor((Date.now() - startedAt) / 1000);
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

/** The overlay must not appear in its own screenshot. */
const OVERLAY_HOST_ID = "teachonce-overlay-host";

function nextFrames(): Promise<void> {
  return new Promise((r) =>
    requestAnimationFrame(() => requestAnimationFrame(() => r())),
  );
}

/** Null means the shot was refused — never fabricate a placeholder as evidence. */
async function grabShot(): Promise<string | null> {
  try {
    const res = (await chrome.runtime?.sendMessage({
      type: "TEACHONCE_CAPTURE_SHOT",
    })) as {
      dataUrl: string | null;
    };
    return res?.dataUrl ?? null;
  } catch {
    return null;
  }
}

export function Overlay() {
  const recorderRef = useRef<SessionRecorder | null>(null);
  const [state, setState] = useState<RecorderState>(IDLE);
  const [shotFailed, setShotFailed] = useState(false);
  /* Pre-record countdown. It cannot live on the recorder: 27:146 routes Start
     through the countdown *before* a recorder exists, so the recorder's own
     countdown (used by re-record) is not available yet. */
  const [preCount, setPreCount] = useState<number | null>(null);
  const preToken = useRef(0);
  const [, setNow] = useState(0);
  /* Success toast 136:723. One line, then it goes; the panel and the timeline
     are where a durable record of what happened lives. */
  const [toast, setToast] = useState<string | null>(null);
  const toastToken = useRef(0);

  const pushState = useCallback((s: RecorderState) => {
    setState(s);
    void chrome.runtime
      ?.sendMessage({
        type: "TEACHONCE_STATE",
        state: s,
      } satisfies ExtensionMessage)
      .catch(() => undefined);
  }, []);

  const showToast = useCallback((text: string) => {
    const token = ++toastToken.current;
    setToast(text);
    window.setTimeout(() => {
      if (token === toastToken.current) setToast(null);
    }, 3200);
  }, []);

  const start = useCallback(
    (workflowName?: string) => {
      if (recorderRef.current) return;
      const rec = new SessionRecorder();
      recorderRef.current = rec;
      rec.subscribe(pushState);
      rec.start(workflowName);
    },
    [pushState],
  );

  const stop = useCallback(() => {
    const rec = recorderRef.current;
    if (!rec) return;
    const session = rec.stop();
    void chrome.runtime
      ?.sendMessage({
        type: "TEACHONCE_SESSION",
        session,
      } satisfies ExtensionMessage)
      .catch(() => undefined);
    rec.dispose();
    recorderRef.current = null;
    setState(IDLE);
  }, []);

  /** 3b: ~700 ms per numeral, Esc cancels, then recording begins. */
  const startWithCountdown = useCallback(
    async (workflowName?: string) => {
      if (recorderRef.current) return;
      const token = ++preToken.current;
      for (let n = 3; n >= 1; n -= 1) {
        if (token !== preToken.current) return;
        setPreCount(n);
        await new Promise((r) => window.setTimeout(r, 700));
      }
      if (token !== preToken.current) return;
      setPreCount(null);
      /* Name the session after the workflow set up in the dashboard, then
         clear it so the next recording does not inherit it. */
      let name = workflowName;
      try {
        const v = await chrome.storage?.local?.get(PENDING_WORKFLOW_KEY);
        const pending = v?.[PENDING_WORKFLOW_KEY] as
          { name?: string } | undefined;
        if (!name && pending?.name) name = pending.name;
        if (pending) await chrome.storage.local.remove(PENDING_WORKFLOW_KEY);
      } catch {
        /* no storage in the harness; record unnamed */
      }
      start(name);
    },
    [start],
  );

  const cancelPreCount = useCallback(() => {
    preToken.current += 1;
    setPreCount(null);
  }, []);

  const phaseCut = useCallback(() => recorderRef.current?.markPhaseCut(), []);

  const capture = useCallback(async () => {
    // Hide the toolbar (and the countdown scrim) for the duration of the shot,
    // otherwise every capture carries TeachOnce's own chrome.
    const host = document.getElementById(OVERLAY_HOST_ID);
    const prev = host?.style.visibility ?? "";
    if (host) host.style.visibility = "hidden";
    try {
      await nextFrames();
      const thumb = await grabShot();
      if (thumb) {
        setShotFailed(false);
        recorderRef.current?.markCapture(thumb);
      } else {
        setShotFailed(true);
        window.setTimeout(() => setShotFailed(false), 2400);
      }
    } finally {
      if (host) host.style.visibility = prev;
    }
  }, []);

  const rename = useCallback((id: string, title: string) => {
    recorderRef.current?.renamePhase(id, title);
  }, []);

  const reRecord = useCallback(
    async (phaseId?: string) => {
      const rec = recorderRef.current;
      if (!rec) return;
      const phase = rec.getState().phases.find((p) => p.id === phaseId);
      const label = phase ? `Phase ${phase.index} · ${phase.title}` : "";
      const finished = await rec.runCountdown(3, label);
      if (!finished) return;
      rec.markPhaseCut();
      /* 150:1080 — the only re-record outcome the overlay can report on its own. */
      if (phase) {
        const shots = phase.captureCount;
        showToast(
          `Phase ${phase.index} re-recorded · ${shots} ${shots === 1 ? "image" : "images"} updated`,
        );
      }
    },
    [showToast],
  );

  const cancelReRecord = useCallback(
    () => recorderRef.current?.cancelCountdown(),
    [],
  );

  // Control messages from the background / side panel (and a window event for the harness).
  useEffect(() => {
    const handle = (msg: ExtensionMessage) => {
      switch (msg.type) {
        case "TEACHONCE_START":
          start(msg.workflowName);
          break;
        case "TEACHONCE_STOP":
          stop();
          break;
        case "TEACHONCE_PHASE_CUT":
          phaseCut();
          break;
        case "TEACHONCE_CAPTURE":
          void capture();
          break;
        case "TEACHONCE_RENAME_PHASE":
          rename(msg.id, msg.title);
          break;
        case "TEACHONCE_RERECORD":
          void reRecord(msg.phaseId);
          break;
        case "TEACHONCE_CANCEL_RERECORD":
          cancelReRecord();
          break;
        case "TEACHONCE_TOAST":
          showToast(msg.text);
          break;
      }
    };
    const runtimeListener = (raw: unknown) => handle(raw as ExtensionMessage);
    const eventListener = (e: Event) =>
      handle((e as CustomEvent<ExtensionMessage>).detail);

    chrome.runtime?.onMessage?.addListener(runtimeListener);
    window.addEventListener("teachonce:control", eventListener);
    return () => {
      chrome.runtime?.onMessage?.removeListener(runtimeListener);
      window.removeEventListener("teachonce:control", eventListener);
    };
  }, [
    start,
    stop,
    phaseCut,
    capture,
    rename,
    reRecord,
    cancelReRecord,
    showToast,
  ]);

  // Esc cancels a re-record countdown.
  useEffect(() => {
    const counting = state.status === "countdown" || preCount !== null;
    if (!counting) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      if (preCount !== null) cancelPreCount();
      else cancelReRecord();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [state.status, preCount, cancelReRecord, cancelPreCount]);

  // 1s tick for the elapsed timer.
  useEffect(() => {
    if (state.status === "idle") return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [state.status]);

  useEffect(() => () => recorderRef.current?.dispose(), []);

  const preRecording = preCount !== null;
  const counting = state.status === "countdown" || preRecording;
  const countValue = preCount ?? state.countdownValue ?? 3;
  const recordingNow =
    state.status === "recording" ||
    state.status === "capture-confirmed" ||
    state.status === "phasecut-confirmed";
  /* A re-record countdown happens inside a live session, so the bar keeps REC
     and the running timer. Only the pre-record countdown is truly compact.
     30:98 draws one Inert variant for both; showing "Start / 00:00" mid-session
     would state something untrue, so Inert here means the dimming, not the
     compact layout. Flagged for the team. */
  const sessionLive = state.startedAt !== null && !preRecording;
  const live = recordingNow || (counting && sessionLive);
  const captureConfirmed = state.status === "capture-confirmed";
  const phaseCutConfirmed = state.status === "phasecut-confirmed";

  /* 195:5 "Keyboard & semantics": the timer must not announce every second, and
     state changes use polite live regions. The timer carries no live region;
     this one speaks only when the session itself changes state. */
  const announcement = counting
    ? ""
    : phaseCutConfirmed
      ? "Phase cut"
      : captureConfirmed
        ? "Evidence captured"
        : live
          ? "Recording"
          : "Recorder ready";

  return (
    <>
      {counting && (
        <div className="to-countdown" role="status">
          <span className="to-count-halo" aria-hidden="true" />
          <span className="to-count">{countValue || 3}</span>
          <span className="to-count-title">
            {preRecording ? "Ready to record" : "Ready to re-record"}
          </span>
          {/* 30:15 — the input guard. The design carries no Esc hint; Esc still
              cancels, but it is undiscoverable. Raised as a decision. */}
          <span className="to-count-guard">
            Interaction is paused until the countdown completes
          </span>
          {!preRecording && state.countdownLabel && (
            <span className="to-count-label">{state.countdownLabel}</span>
          )}
        </div>
      )}

      {/* Recorder Ready Hint 173:1987 — only before a session starts; Live
          Session 70:119 does not draw it. */}
      {!live && !counting && (
        <div className="to-ready-hint">
          <span className="to-ready-title">Ready to teach</span>
          <span className="to-ready-desc">
            Open the target page, then press Start.
          </span>
        </div>
      )}

      {/* TeachOnce / Context Hint 173:1944. Drawn inside the page in both
          frames, but the overlay cannot place anything inside someone else's
          layout, so it anchors to the viewport corner it sits in. It says what
          is and is not being captured, so it stays up for the whole session. */}
      {!counting && (
        <div className="to-context-hint">
          Recording only this Chrome tab · Sensitive fields are redacted
        </div>
      )}

      {/* Success toast 136:723 / 150:1080 */}
      {toast && (
        <div className="to-toast" role="status">
          <span className="to-toast-check" aria-hidden="true">
            ✓
          </span>
          {toast}
        </div>
      )}

      <span className="to-sr" aria-live="polite" aria-atomic="true">
        {announcement}
      </span>

      <div className="to-root">
        {/* Compact 412 (Idle/Inert) vs live 492: the REC pill is 76 + 4 gap = 80,
            exactly the delta, so width is the only thing that moves. */}
        <div
          className="to-bar"
          /* Two independent axes: `data-state` is the visual treatment
             (Inert dims), `data-compact` is the layout. They diverge during a
             re-record, where the bar is dimmed but still 492 wide because REC
             is still on screen. */
          data-state={counting ? "inert" : live ? "live" : "idle"}
          data-compact={live ? undefined : true}
          role="toolbar"
          aria-label="TeachOnce recorder"
        >
          {live && (
            <span className="to-rec">
              <span className="to-rec-dot" />
              REC
            </span>
          )}

          <span className="to-time">
            {live ? fmtElapsed(state.startedAt) : "00:00"}
          </span>

          <button
            type="button"
            className="to-action"
            data-confirmed={phaseCutConfirmed || undefined}
            onClick={phaseCut}
            disabled={!live}
          >
            <Icon name={phaseCutConfirmed ? "check" : "scissors"} size={16} />
            <span>{phaseCutConfirmed ? "Phase cut" : "Phase Cut"}</span>
          </button>

          <button
            type="button"
            className="to-action"
            data-confirmed={captureConfirmed || undefined}
            data-failed={shotFailed || undefined}
            onClick={() => void capture()}
            disabled={!live}
            title={
              shotFailed
                ? "Bring this tab to the front, then capture again."
                : undefined
            }
          >
            <Icon
              name={shotFailed ? "info" : captureConfirmed ? "check" : "camera"}
              size={16}
            />
            <span>
              {shotFailed
                ? "Tab not in front"
                : captureConfirmed
                  ? "Captured"
                  : "Capture"}
            </span>
          </button>

          {/* One toggle, never two buttons: Start in compact, Stop when live.
              27:146 — Start routes through the countdown, it does not record
              directly. Stop never becomes a solid red button. */}
          <button
            type="button"
            className="to-toggle"
            data-live={live || undefined}
            onClick={live ? stop : () => void startWithCountdown()}
            disabled={counting}
          >
            <Icon name={live ? "stop" : "play"} size={14} />
            <span>{live ? "Stop" : "Start"}</span>
          </button>
        </div>
      </div>
    </>
  );
}
