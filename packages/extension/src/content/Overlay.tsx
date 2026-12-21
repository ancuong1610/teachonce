import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import {
  Icon,
  SessionRecorder,
  type ExtensionMessage,
  type RecordedSession,
  type RecorderState,
} from "@teachonce/shared";

import { PENDING_WORKFLOW_KEY, TOOLBAR_POSITION_KEY } from "../config";

type ToolbarPos = { left: number; top: number };

/** Gap kept between a moved toolbar and the viewport edge. */
const EDGE_PX = 8;
const BAR_HEIGHT = 72;
/** Where the toolbar lives by default — top 14, horizontally centred. */
const HOME_TOP = 14;
/** Dropped this close to home, it snaps back to the centre. */
const SNAP_PX = 28;

function clampPos(p: ToolbarPos, width: number): ToolbarPos {
  const maxLeft = Math.max(EDGE_PX, window.innerWidth - width - EDGE_PX);
  const maxTop = Math.max(EDGE_PX, window.innerHeight - BAR_HEIGHT - EDGE_PX);
  return {
    left: Math.round(Math.min(maxLeft, Math.max(EDGE_PX, p.left))),
    top: Math.round(Math.min(maxTop, Math.max(EDGE_PX, p.top))),
  };
}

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

/* ---------- countdown numeral placement ----------
   The numeral, its ring and its halo share one 240-unit SVG stage, so they
   scale together at every viewport size. The numeral is centred on its ink,
   not its line box: where a digit sits inside its line box depends on the
   font, which differs by OS and page, and a fixed offset left it visibly low
   on some pages. Must match --font in overlay.css. */
const COUNT_FONT =
  '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';
const STAGE = 240;
const COUNT_SIZE = 196; // 190px at the 232px Figma stage
const inkCache = new Map<
  string,
  { x: number; y: number; anchor: "start" | "middle" }
>();

function inkCentre(text: string) {
  const hit = inkCache.get(text);
  if (hit) return hit;
  const c = STAGE / 2;
  // Fallback if canvas is unavailable: middle anchor, digit height ~0.72em.
  let pos: { x: number; y: number; anchor: "start" | "middle" } = {
    x: c,
    y: c + COUNT_SIZE * 0.36,
    anchor: "middle",
  };
  try {
    const ctx = document.createElement("canvas").getContext("2d");
    if (ctx) {
      ctx.font = `400 ${COUNT_SIZE}px ${COUNT_FONT}`;
      const m = ctx.measureText(text);
      if (m.actualBoundingBoxAscent > 0) {
        // Ink spans [x - left, x + right] and [y - ascent, y + descent].
        pos = {
          x: c - (m.actualBoundingBoxRight - m.actualBoundingBoxLeft) / 2,
          y: c + (m.actualBoundingBoxAscent - m.actualBoundingBoxDescent) / 2,
          anchor: "start",
        };
      }
    }
  } catch {
    /* keep the fallback */
  }
  inkCache.set(text, pos);
  return pos;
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
  /* Shutter flash after a successful capture. Keyed so two captures in a row
     each flash; it starts only once the shot is taken, so it is never in it. */
  const [flash, setFlash] = useState(0);
  /* If saving the finished recording to extension storage fails, keep it in
     memory so the user sees the error and can download it (clearly labelled
     as not redacted). */
  const [saveFailure, setSaveFailure] = useState<{
    session: RecordedSession;
    error: string;
  } | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const pushState = useCallback((s: RecorderState) => {
    setState(s);
    // Do not overwrite the panel with idle/new phases on stop before
    // TEACHONCE_SESSION finishes saving to storage.
    if (s.status === "idle") return;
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

  const downloadUnsaved = useCallback(async (session: RecordedSession) => {
    setDownloadError(null);
    try {
      const res = (await chrome.runtime?.sendMessage({
        type: "TEACHONCE_DOWNLOAD_UNSAVED",
        session,
        filename: `teachonce-unsaved-NOT-REDACTED-${session.id}.json`,
      } satisfies ExtensionMessage)) as { ok?: boolean; error?: string } | undefined;
      if (!res?.ok) {
        setDownloadError(
          res?.error ?? "Could not download the unsaved recording.",
        );
      }
    } catch (e) {
      setDownloadError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const stop = useCallback(async () => {
    const rec = recorderRef.current;
    if (!rec) return;
    const session = rec.stop();
    rec.dispose();
    recorderRef.current = null;
    setState(IDLE);
    setDownloadError(null);
    try {
      const res = (await chrome.runtime?.sendMessage({
        type: "TEACHONCE_SESSION",
        session,
      } satisfies ExtensionMessage)) as { ok?: boolean; error?: string } | undefined;
      if (!res?.ok) {
        setSaveFailure({
          session,
          error:
            res?.error ?? "The extension did not confirm saving the recording.",
        });
      } else {
        setSaveFailure(null);
      }
    } catch (e) {
      setSaveFailure({
        session,
        error: e instanceof Error ? e.message : String(e),
      });
    }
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
    /* The host carries visibility:visible !important, so hiding must be
       important too or it would be ignored and TeachOnce would be in the shot. */
    if (host) host.style.setProperty("visibility", "hidden", "important");
    try {
      await nextFrames();
      const thumb = await grabShot();
      if (thumb) {
        setShotFailed(false);
        recorderRef.current?.markCapture(thumb);
        setFlash((k) => k + 1);
      } else {
        setShotFailed(true);
        window.setTimeout(() => setShotFailed(false), 2400);
      }
    } finally {
      if (host) host.style.setProperty("visibility", "visible", "important");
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
          void stop();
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
    const runtimeListener = (
      raw: unknown,
      _sender: chrome.runtime.MessageSender,
      sendResponse: (response?: unknown) => void,
    ) => {
      const msg = raw as ExtensionMessage;
      if (msg.type === "TEACHONCE_PING_RECORDER") {
        sendResponse({ live: recorderRef.current !== null });
        return false;
      }
      if (msg.type === "TEACHONCE_STOP") {
        const live = recorderRef.current !== null;
        sendResponse({ live });
        if (live) void stop();
        return false;
      }
      handle(msg);
      return false;
    };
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

  /* ---------- moving the toolbar ----------
     195:5 says the toolbar "remains top-centered". It moves anyway, by the
     product owner's call: at the top centre it covers the header, menu or
     search box of many pages — the very controls a person is trying to teach.
     It still starts there, snaps back when dropped near it, and remembers where
     it was put on each site. Logged as a deviation in docs/handover.md. */
  const barWidth = live ? 492 : 412;
  const barRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<ToolbarPos | null>(null);
  const posRef = useRef<ToolbarPos | null>(null);
  posRef.current = pos;
  const [dragging, setDragging] = useState(false);
  const [settling, setSettling] = useState(false);
  const dragRef = useRef<{
    dx: number;
    dy: number;
    startX: number;
    startY: number;
    moved: boolean;
    lastX: number;
    tilt: number;
    still: number;
  } | null>(null);

  const isNearHome = (p: ToolbarPos | null) =>
    p !== null &&
    Math.abs(p.left + barWidth / 2 - window.innerWidth / 2) < SNAP_PX &&
    Math.abs(p.top - HOME_TOP) < SNAP_PX;

  const setTilt = (deg: number) =>
    barRef.current?.style.setProperty("--tilt", `${deg.toFixed(2)}deg`);

  useEffect(() => {
    void chrome.storage?.local
      ?.get(TOOLBAR_POSITION_KEY)
      .then((v) => {
        const all = v?.[TOOLBAR_POSITION_KEY] as
          Record<string, ToolbarPos> | undefined;
        const saved = all?.[window.location.origin];
        if (saved) setPos(saved);
      })
      .catch(() => undefined);
  }, []);

  const savePos = useCallback((p: ToolbarPos | null) => {
    void chrome.storage?.local
      ?.get(TOOLBAR_POSITION_KEY)
      .then((v) => {
        const all = {
          ...((v?.[TOOLBAR_POSITION_KEY] as
            Record<string, ToolbarPos> | undefined) ?? {}),
        };
        if (p) all[window.location.origin] = p;
        else delete all[window.location.origin];
        return chrome.storage.local.set({ [TOOLBAR_POSITION_KEY]: all });
      })
      .catch(() => undefined);
  }, []);

  /* A moved toolbar stays inside the viewport when the window shrinks or the
     bar widens from 412 to 492 for recording. */
  const moved = pos !== null;
  useEffect(() => {
    if (!moved) return;
    const fit = () =>
      setPos((p) => {
        if (!p) return p;
        const c = clampPos(p, barWidth);
        return c.left === p.left && c.top === p.top ? p : c;
      });
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [moved, barWidth]);

  /* Returning home is the one move that animates, so it reads as a place the
     toolbar belongs rather than a jump. */
  const resetPos = useCallback(() => {
    setSettling(true);
    posRef.current = null;
    setPos(null);
    savePos(null);
    window.setTimeout(() => setSettling(false), 360);
  }, [savePos]);

  const beginDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || counting) return;
    const target = e.target as HTMLElement;
    /* Enabled buttons keep their click. Disabled ones have nothing to do, and in
       the idle toolbar they are most of the bar, so they are somewhere to hold. */
    if (target.closest("button:not(:disabled)") && !target.closest(".to-grip"))
      return;
    const r = e.currentTarget.getBoundingClientRect();
    dragRef.current = {
      dx: e.clientX - r.left,
      dy: e.clientY - r.top,
      startX: e.clientX,
      startY: e.clientY,
      moved: false,
      lastX: e.clientX,
      tilt: 0,
      still: 0,
    };
  };

  const moveDrag = (e: ReactPointerEvent<HTMLDivElement>) => {
    const d = dragRef.current;
    if (!d) return;
    if (!d.moved) {
      // A few pixels of wobble on a click is not a drag.
      if (Math.hypot(e.clientX - d.startX, e.clientY - d.startY) < 4) return;
      d.moved = true;
      setDragging(true);
      /* Capture only now. Capturing on pointerdown sent the following click
         and dblclick to the bar instead of the grip, so double-click never
         reached the reset — the first real-extension test caught it. */
      try {
        e.currentTarget.setPointerCapture(e.pointerId);
      } catch {
        /* without capture the drag still follows the pointer inside the bar */
      }
    }
    const next = clampPos(
      { left: e.clientX - d.dx, top: e.clientY - d.dy },
      barWidth,
    );
    posRef.current = next;
    setPos(next);

    /* The bar leans a few degrees into a fast sideways drag and rights itself
       when the pointer rests, so it feels carried rather than teleported. */
    d.tilt = Math.max(
      -2.5,
      Math.min(2.5, d.tilt * 0.6 + (e.clientX - d.lastX) * 0.2),
    );
    d.lastX = e.clientX;
    setTilt(d.tilt);
    window.clearTimeout(d.still);
    d.still = window.setTimeout(() => {
      d.tilt = 0;
      setTilt(0);
    }, 90);
  };

  const endDrag = () => {
    const d = dragRef.current;
    dragRef.current = null;
    if (!d?.moved) return;
    window.clearTimeout(d.still);
    setTilt(0);
    setDragging(false);
    const p = posRef.current;
    if (!p) return;
    if (isNearHome(p)) resetPos();
    else savePos(p);
  };

  const nudge = (e: ReactKeyboardEvent<HTMLButtonElement>) => {
    if (e.key === "Home") {
      e.preventDefault();
      resetPos();
      return;
    }
    const step = e.shiftKey ? 64 : 16;
    const delta: Record<string, [number, number]> = {
      ArrowLeft: [-step, 0],
      ArrowRight: [step, 0],
      ArrowUp: [0, -step],
      ArrowDown: [0, step],
    };
    const m = delta[e.key];
    if (!m || !barRef.current) return;
    e.preventDefault();
    const r = barRef.current.getBoundingClientRect();
    const base = posRef.current ?? { left: r.left, top: r.top };
    const next = clampPos(
      { left: base.left + m[0], top: base.top + m[1] },
      barWidth,
    );
    posRef.current = next;
    setPos(next);
    savePos(next);
  };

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
          <div className="to-count-stage">
            <span
              key={`halo-${countValue}`}
              className="to-count-halo"
              aria-hidden="true"
            />
            <svg className="to-count-svg" viewBox={`0 0 ${STAGE} ${STAGE}`}>
              {/* Drains once per numeral, so the wait has a visible shape. */}
              <circle className="to-count-track" cx="120" cy="120" r="112" />
              <circle
                key={`ring-${countValue}`}
                className="to-count-progress"
                cx="120"
                cy="120"
                r="112"
                pathLength={100}
                transform="rotate(-90 120 120)"
              />
              {(() => {
                const text = String(countValue || 3);
                const p = inkCentre(text);
                return (
                  <text
                    key={`n-${countValue}`}
                    className="to-count"
                    x={p.x}
                    y={p.y}
                    textAnchor={p.anchor}
                    fontFamily={COUNT_FONT}
                    fontSize={COUNT_SIZE}
                  >
                    {text}
                  </text>
                );
              })()}
            </svg>
          </div>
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
      {!live && !counting && pos === null && (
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

      {/* Storage failure banner — never silently lose a recording or touch older consent. */}
      {saveFailure && (
        <div
          className="to-toast"
          role="alert"
          style={{
            flexDirection: "column",
            alignItems: "flex-start",
            gap: "6px",
            maxWidth: "360px",
            padding: "10px 12px",
            background: "#fff5f5",
            color: "#7f1d1d",
            border: "1px solid #fecaca",
          }}
        >
          <strong>Could not save recording</strong>
          <span style={{ fontSize: "12px", lineHeight: "16px" }}>
            {saveFailure.error} The older saved recording was not changed.
          </span>
          {downloadError && (
            <span style={{ fontSize: "12px", lineHeight: "16px", fontWeight: 600 }}>
              Download failed: {downloadError}
            </span>
          )}
          <div style={{ display: "flex", gap: "8px", marginTop: "2px" }}>
            <button
              type="button"
              onClick={() => void downloadUnsaved(saveFailure.session)}
              style={{
                padding: "4px 8px",
                fontSize: "12px",
                borderRadius: "6px",
                border: "1px solid #991b1b",
                background: "#991b1b",
                color: "#fff",
                cursor: "pointer",
              }}
            >
              Download unsaved recording (not redacted)
            </button>
            <button
              type="button"
              onClick={() => setSaveFailure(null)}
              style={{
                padding: "4px 8px",
                fontSize: "12px",
                borderRadius: "6px",
                border: "1px solid #fca5a5",
                background: "#fff",
                color: "#7f1d1d",
                cursor: "pointer",
              }}
            >
              Dismiss
            </button>
          </div>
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

      {flash > 0 && (
        <div
          key={flash}
          className="to-flash"
          aria-hidden="true"
          onAnimationEnd={() => setFlash(0)}
        />
      )}

      {/* While dragging, the home slot shows where the toolbar belongs and
          firms up when a drop there would snap it back. */}
      {dragging && (
        <div
          className="to-home"
          data-near={isNearHome(pos) || undefined}
          style={{ width: barWidth }}
          aria-hidden="true"
        />
      )}

      <span className="to-sr" aria-live="polite" aria-atomic="true">
        {announcement}
      </span>

      <div
        className="to-root"
        data-moved={pos ? true : undefined}
        data-dragging={dragging || undefined}
        data-settling={settling || undefined}
        style={pos ? { left: pos.left, top: pos.top } : undefined}
      >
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
          ref={barRef}
          onPointerDown={beginDrag}
          onPointerMove={moveDrag}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
        >
          {/* The grip sits in the bar's top padding, outside the flex row, so
              every Figma region keeps its width. */}
          <button
            type="button"
            className="to-grip"
            aria-label="Move toolbar. Arrow keys move it; Home or double-click puts it back at the top centre."
            title="Drag to move. Double-click to put it back."
            onDoubleClick={resetPos}
            onKeyDown={nudge}
          />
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
            onClick={live ? () => void stop() : () => void startWithCountdown()}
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
