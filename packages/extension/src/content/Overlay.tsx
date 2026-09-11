import { useCallback, useEffect, useRef, useState } from "react";

import { Icon, SessionRecorder, type ExtensionMessage, type RecorderState } from "@teachonce/shared";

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
  return new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())));
}

/** Null means the shot was refused — never fabricate a placeholder as evidence. */
async function grabShot(): Promise<string | null> {
  try {
    const res = (await chrome.runtime?.sendMessage({ type: "TEACHONCE_CAPTURE_SHOT" })) as {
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
  const [, setNow] = useState(0);

  const pushState = useCallback((s: RecorderState) => {
    setState(s);
    void chrome.runtime
      ?.sendMessage({ type: "TEACHONCE_STATE", state: s } satisfies ExtensionMessage)
      .catch(() => undefined);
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
      ?.sendMessage({ type: "TEACHONCE_SESSION", session } satisfies ExtensionMessage)
      .catch(() => undefined);
    rec.dispose();
    recorderRef.current = null;
    setState(IDLE);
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

  const reRecord = useCallback(async (phaseId?: string) => {
    const rec = recorderRef.current;
    if (!rec) return;
    const phase = rec.getState().phases.find((p) => p.id === phaseId);
    const label = phase ? `Phase ${phase.index} · ${phase.title}` : "";
    const finished = await rec.runCountdown(3, label);
    if (finished) rec.markPhaseCut();
  }, []);

  const cancelReRecord = useCallback(() => recorderRef.current?.cancelCountdown(), []);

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
      }
    };
    const runtimeListener = (raw: unknown) => handle(raw as ExtensionMessage);
    const eventListener = (e: Event) => handle((e as CustomEvent<ExtensionMessage>).detail);

    chrome.runtime?.onMessage?.addListener(runtimeListener);
    window.addEventListener("teachonce:control", eventListener);
    return () => {
      chrome.runtime?.onMessage?.removeListener(runtimeListener);
      window.removeEventListener("teachonce:control", eventListener);
    };
  }, [start, stop, phaseCut, capture, rename, reRecord, cancelReRecord]);

  // Esc cancels a re-record countdown.
  useEffect(() => {
    if (state.status !== "countdown") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        cancelReRecord();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [state.status, cancelReRecord]);

  // 1s tick for the elapsed timer.
  useEffect(() => {
    if (state.status === "idle") return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [state.status]);

  useEffect(() => () => recorderRef.current?.dispose(), []);

  if (state.status === "idle") return null;

  const captured = state.status === "capture-feedback";
  const counting = state.status === "countdown";

  return (
    <>
      {counting && (
        <div className="to-countdown" role="status">
          <span className="to-count">{state.countdownValue || 3}</span>
          <span className="to-count-title">Ready to re-record</span>
          {state.countdownLabel && <span className="to-count-label">{state.countdownLabel}</span>}
          <button type="button" className="to-count-cancel" onClick={cancelReRecord}>
            Press <kbd>Esc</kbd> to cancel
          </button>
        </div>
      )}

      <div className="to-root">
        <div className={`to-bar${counting ? " to-bar--dim" : ""}`} role="toolbar" aria-label="TeachOnce recorder">
        <span className="to-rec">
          <span className="to-rec-dot" />
          REC
        </span>
        <span className="to-time">{fmtElapsed(state.startedAt)}</span>

        <button type="button" className="to-action" onClick={phaseCut} disabled={counting}>
          <Icon name="scissors" size={15} />
          <span>Phase Cut</span>
        </button>

        <button
          type="button"
          className={`to-action${captured ? " to-action--done" : ""}${
            shotFailed ? " to-action--failed" : ""
          }`}
          onClick={() => void capture()}
          disabled={counting}
          title={shotFailed ? "Bring this tab to the front, then capture again." : undefined}
        >
          <Icon name={shotFailed ? "info" : captured ? "check" : "camera"} size={15} />
          <span>{shotFailed ? "Tab not in front" : captured ? "Captured" : "Capture"}</span>
        </button>

          <button type="button" className="to-stop" onClick={stop}>
            <Icon name="stop" size={14} />
            <span>Stop</span>
          </button>
        </div>
      </div>
    </>
  );
}
