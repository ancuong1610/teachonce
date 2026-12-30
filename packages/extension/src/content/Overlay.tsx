import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";

import {
  Icon,
  type ExtensionMessage,
  type RecorderState,
} from "@teachonce/shared";

import {
  DASHBOARD_ORIGIN,
  PENDING_WORKFLOW_KEY,
  STATE_STORAGE_KEY,
  TOOLBAR_POSITION_KEY,
  TOUR_SEEN_STORAGE_KEY,
} from "../config";

type ToolbarPos = { left: number; top: number };

/** Gap kept between a moved toolbar and the viewport edge. */
const EDGE_PX = 8;
const BAR_HEIGHT = 72;
/** Toolbar widths computed so no button label is clipped. */
const BAR_WIDTH_IDLE = 536;
const BAR_WIDTH_LIVE = 524;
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

/** How long each countdown numeral holds: a clear beat each, a little quicker every time. */
const BEAT_MS: Record<number, number> = { 3: 950, 2: 800, 1: 650 };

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
        if (text === "1") {
          // The serif/flag at the top-left pulls the bounding box left of the
          // stem. Sample the horizontal row at the digit's vertical midpoint
          // where only the stem exists, and centre that stem on c.
          const w = Math.ceil(COUNT_SIZE);
          const h = Math.ceil(COUNT_SIZE);
          const sample = document.createElement("canvas");
          sample.width = w;
          sample.height = h;
          const pctx = sample.getContext("2d");
          if (pctx) {
            pctx.font = `400 ${COUNT_SIZE}px ${COUNT_FONT}`;
            pctx.fillStyle = "#000";
            const drawX = w * 0.25;
            const drawY = h * 0.85;
            pctx.fillText(text, drawX, drawY);
            const midY = Math.round(
              drawY - (m.actualBoundingBoxAscent - m.actualBoundingBoxDescent) / 2,
            );
            const row = pctx.getImageData(0, midY, w, 1).data;
            let minX = w;
            let maxX = -1;
            for (let x = 0; x < w; x += 1) {
              if (row[x * 4 + 3] > 128) {
                if (x < minX) minX = x;
                if (x > maxX) maxX = x;
              }
            }
            if (maxX >= minX) {
              const stemOffset = (minX + maxX) / 2 - drawX;
              pos = {
                x: c - stemOffset,
                y: c + (m.actualBoundingBoxAscent - m.actualBoundingBoxDescent) / 2,
                anchor: "start",
              };
            }
          }
        }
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

/* Title, text, and the toolbar buttons the step is about. */
const TOUR = [
  ["Do your task once", "Press Record, then work the way you always do.", [".to-toggle"]],
  ["Mark each part", "Press New step at each new part, Screenshot to keep a picture, and Stop at the end.", [".to-step", ".to-shot"]],
  ["Check, then send", "After Stop, this panel on the right shows your recording. Black out anything private; nothing is sent until you confirm. To come back to TeachOnce, press its icon at the top of your browser.", []],
] as const;
const PANEL_PAGE = 2;

const tellPanel = (type: "TEACHONCE_OPEN_PANEL" | "TEACHONCE_CLOSE_PANEL") =>
  void chrome.runtime.sendMessage({ type } satisfies ExtensionMessage)?.catch(() => undefined);

/** Three short lines, each beside what it talks about, until finished or skipped once. */
function TourCard({ replay, onReplayed }: { replay: boolean; onReplayed: () => void }) {
  const [page, setPage] = useState<number | null>(null);
  const [ring, setRing] = useState<{ left: number; top: number; width: number; height: number } | null>(null);
  const card = useRef<HTMLElement>(null);

  useEffect(() => {
    void chrome.storage.local.get(TOUR_SEEN_STORAGE_KEY).then((store) => {
      if (!store[TOUR_SEEN_STORAGE_KEY]) setPage(0);
    });
  }, []);

  /* The "?" starts it again, finished or not. */
  useEffect(() => {
    if (!replay) return;
    setPage(0);
    onReplayed();
  }, [replay, onReplayed]);

  /* One button is marked on itself; two share one frame, so they never run
     into each other. */
  useLayoutEffect(() => {
    setRing(null);
    if (page === null || !card.current) return;
    const root = card.current.getRootNode() as ParentNode;
    const targets = TOUR[page][2]
      .map((selector) => root.querySelector<HTMLElement>(selector))
      .filter((el): el is HTMLElement => el !== null);
    if (!targets.length) return;
    targets.forEach((el) => el.setAttribute("data-tour-target", ""));
    const unmark = () => targets.forEach((el) => el.removeAttribute("data-tour-target"));
    if (targets.length === 1) return unmark;
    /* Follow the toolbar every frame: it slides, resizes and can be dragged. */
    let frame = 0;
    let drawn = "";
    const follow = () => {
      const rects = targets.map((el) => el.getBoundingClientRect());
      const left = Math.min(...rects.map((r) => r.left)) - 2;
      const top = Math.min(...rects.map((r) => r.top)) - 2;
      const next = {
        left,
        top,
        width: Math.max(...rects.map((r) => r.right)) + 2 - left,
        height: Math.max(...rects.map((r) => r.bottom)) + 2 - top,
      };
      if (JSON.stringify(next) !== drawn) {
        drawn = JSON.stringify(next);
        setRing(next);
      }
      frame = window.requestAnimationFrame(follow);
    };
    follow();
    return () => {
      window.cancelAnimationFrame(frame);
      unmark();
    };
  }, [page]);

  /* Whatever the tour opened closes when it leaves that step, however it leaves. */
  useEffect(() => {
    if (page !== PANEL_PAGE) return;
    return () => tellPanel("TEACHONCE_CLOSE_PANEL");
  }, [page]);

  if (page === null) return null;
  const [title, body] = TOUR[page];
  const last = page === TOUR.length - 1;
  const done = () => {
    setPage(null);
    void chrome.storage.local.set({ [TOUR_SEEN_STORAGE_KEY]: true });
  };
  const next = () => {
    if (last) return done();
    /* Chrome opens the panel only from a click, so ask during this one. */
    if (page + 1 === PANEL_PAGE) tellPanel("TEACHONCE_OPEN_PANEL");
    setPage(page + 1);
  };
  return (
    <>
    {ring && <div className="to-tour-ring" style={ring} aria-hidden="true" />}
    <section
      ref={card}
      className="to-tour"
      aria-label="How TeachOnce works"
    >
      <p className="to-tour-count">
        {page + 1} of {TOUR.length}
      </p>
      <h2>{title}</h2>
      <p>{body}</p>
      <div className="to-tour-actions">
        <button type="button" onClick={done}>
          Skip
        </button>
        {page > 0 && (
          <button type="button" onClick={() => setPage(page - 1)}>
            Back
          </button>
        )}
        <button type="button" data-primary onClick={next}>
          {last ? "Got it" : "Next"}
        </button>
      </div>
    </section>
    </>
  );
}

export function Overlay() {
  const [state, setState] = useState<RecorderState>(IDLE);
  const [confirmKind, setConfirmKind] = useState<
    "capture-confirmed" | "phasecut-confirmed" | null
  >(null);
  const confirmToken = useRef(0);
  const [shotFailed, setShotFailed] = useState(false);
  /* Pre-record countdown. */
  const [preCount, setPreCount] = useState<number | null>(null);
  const preToken = useRef(0);
  const [, setNow] = useState(0);
  /* Success toast 136:723. */
  const [toast, setToast] = useState<string | null>(null);
  const toastToken = useRef(0);
  /* Shutter flash after a successful capture. */
  const [flash, setFlash] = useState(0);
  /* While nothing is recorded the toolbar is a small notch; this is the user
     having opened it on this page. */
  const [open, setOpen] = useState(false);
  const [revealing, setRevealing] = useState(false);
  /* A new workflow is waiting to be recorded: point at Record. */
  const [wanted, setWanted] = useState(false);
  const [replay, setReplay] = useState(false);
  const replayed = useCallback(() => setReplay(false), []);
  const prevHiddenRef = useRef(true);

  const flashConfirm = useCallback(
    (kind: "capture-confirmed" | "phasecut-confirmed") => {
      const token = ++confirmToken.current;
      setConfirmKind(kind);
      window.setTimeout(() => {
        if (token === confirmToken.current) setConfirmKind(null);
      }, 1200);
    },
    [],
  );

  // Sync live state from storage so every tab's toolbar stays in sync.
  useEffect(() => {
    void chrome.storage?.local
      ?.get(STATE_STORAGE_KEY)
      .then((v) => {
        const next = v?.[STATE_STORAGE_KEY] as RecorderState | undefined;
        if (next) setState(next);
      })
      .catch(() => undefined);

    const onChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      area: string,
    ) => {
      if (area !== "local") return;
      if (changes[STATE_STORAGE_KEY]) {
        const next = changes[STATE_STORAGE_KEY].newValue as RecorderState | undefined;
        setState(next ?? IDLE);
      }
    };
    chrome.storage?.onChanged?.addListener(onChange);
    return () => chrome.storage?.onChanged?.removeListener(onChange);
  }, []);

  const showToast = useCallback((text: string) => {
    const token = ++toastToken.current;
    setToast(text);
    window.setTimeout(() => {
      if (token === toastToken.current) setToast(null);
    }, 3200);
  }, []);

  const start = useCallback((workflowName?: string) => {
    void chrome.runtime
      ?.sendMessage({
        type: "TEACHONCE_START",
        workflowName,
      } satisfies ExtensionMessage)
      .catch(() => undefined);
  }, []);

  const stop = useCallback(async () => {
    try {
      await chrome.runtime?.sendMessage({
        type: "TEACHONCE_STOP",
      } satisfies ExtensionMessage);
    } catch {
      /* ignore */
    }
  }, []);

  /** 3b: ~500 ms per numeral, Esc cancels, then recording begins. */
  const startWithCountdown = useCallback(
    async (workflowName?: string) => {
      if (state.status !== "idle") return;
      const token = ++preToken.current;
      for (let n = 3; n >= 1; n -= 1) {
        if (token !== preToken.current) return;
        setPreCount(n);
        await new Promise((r) => window.setTimeout(r, BEAT_MS[n]));
      }
      if (token !== preToken.current) return;
      setPreCount(null);
      start(workflowName);
    },
    [start, state.status],
  );

  const cancelPreCount = useCallback(() => {
    preToken.current += 1;
    setPreCount(null);
  }, []);

  const phaseCut = useCallback(() => {
    void chrome.runtime
      ?.sendMessage({ type: "TEACHONCE_PHASE_CUT" } satisfies ExtensionMessage)
      .then((res: unknown) => {
        if ((res as { ok?: boolean } | undefined)?.ok) {
          flashConfirm("phasecut-confirmed");
        }
      })
      .catch(() => undefined);
  }, [flashConfirm]);

  const capture = useCallback(async () => {
    const host = document.getElementById(OVERLAY_HOST_ID);
    if (host) {
      host.style.setProperty("visibility", "hidden", "important");
      host.style.setProperty("opacity", "0", "important");
    }
    try {
      await nextFrames();
      const thumb = await grabShot();
      if (thumb) {
        setShotFailed(false);
        flashConfirm("capture-confirmed");
        setFlash((k) => k + 1);
      } else {
        setShotFailed(true);
        window.setTimeout(() => setShotFailed(false), 2400);
      }
    } finally {
      if (host) {
        host.style.setProperty("visibility", "visible", "important");
        host.style.setProperty("opacity", "1", "important");
      }
    }
  }, [flashConfirm]);

  const rename = useCallback((id: string, title: string) => {
    void chrome.runtime
      ?.sendMessage({
        type: "TEACHONCE_RENAME_PHASE",
        id,
        title,
      } satisfies ExtensionMessage)
      .catch(() => undefined);
  }, []);

  /* A new workflow may be waiting for this very page. */
  useEffect(() => {
    void chrome.runtime
      ?.sendMessage({ type: "TEACHONCE_TOOLBAR_READY" } satisfies ExtensionMessage)
      ?.then((res: unknown) => {
        if (!(res as { show?: boolean } | undefined)?.show) return;
        setOpen(true);
        setWanted(true);
      })
      .catch(() => undefined);
  }, []);

  // Control messages from the harness / runtime.
  useEffect(() => {
    const handle = (msg: ExtensionMessage) => {
      switch (msg.type) {
        case "TEACHONCE_SHOW_TOOLBAR":
          setOpen(true);
          void chrome.storage.local.get(PENDING_WORKFLOW_KEY).then((v) => {
            const at = (v[PENDING_WORKFLOW_KEY] as { at?: number } | undefined)?.at ?? 0;
            setWanted(Date.now() - at < 60 * 60_000);
          });
          break;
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
        case "TEACHONCE_TOAST":
          showToast(msg.text);
          break;
      }
    };
    const runtimeListener = (raw: unknown) => {
      handle(raw as ExtensionMessage);
      return false;
    };

    chrome.runtime?.onMessage?.addListener(runtimeListener);
    return () => {
      chrome.runtime?.onMessage?.removeListener(runtimeListener);
    };
  }, [start, stop, phaseCut, capture, rename, showToast]);

  // Esc cancels a pre-record countdown.
  useEffect(() => {
    if (preCount === null) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      cancelPreCount();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [preCount, cancelPreCount]);

  // 1s tick for the elapsed timer.
  useEffect(() => {
    if (state.status === "idle") return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [state.status]);

  const preRecording = preCount !== null;
  const counting = state.status === "countdown" || preRecording;
  const countValue = preCount ?? state.countdownValue ?? 3;
  const recordingNow =
    state.status === "recording" ||
    state.status === "capture-confirmed" ||
    state.status === "phasecut-confirmed";
  const sessionLive = state.startedAt !== null && !preRecording;
  const live = recordingNow || (counting && sessionLive);

  /* Say so during the recording, not after Send, when what the person does here
     is not arriving. */
  const [missed, setMissed] = useState(false);
  useEffect(() => {
    if (!live) {
      setMissed(false);
      return;
    }
    let timer: number | undefined;
    const check = (e: Event) => {
      const host = document.getElementById(OVERLAY_HOST_ID);
      if (!e.isTrusted || timer !== undefined || e.composedPath().includes(host as EventTarget)) return;
      timer = window.setTimeout(() => {
        timer = undefined;
        void chrome.runtime
          ?.sendMessage({ type: "TEACHONCE_CHECK_CAPTURE" } satisfies ExtensionMessage)
          ?.then((res: unknown) => setMissed((res as { captured?: boolean } | undefined)?.captured === false))
          .catch(() => undefined);
      }, 3000);
    };
    window.addEventListener("click", check, true);
    window.addEventListener("input", check, true);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("click", check, true);
      window.removeEventListener("input", check, true);
    };
  }, [live]);

  const captureConfirmed =
    confirmKind === "capture-confirmed" || state.status === "capture-confirmed";
  const phaseCutConfirmed =
    confirmKind === "phasecut-confirmed" || state.status === "phasecut-confirmed";

  /* ---------- moving the toolbar ----------
     195:5 says the toolbar "remains top-centered". It moves anyway, by the
     product owner's call: at the top centre it covers the header, menu or
     search box of many pages — the very controls a person is trying to teach.
     It still starts there, snaps back when dropped near it, and remembers where
     it was put on each site. Logged as a deviation in docs/handover.md. */
  /* A recording always shows the bar; afterwards it is a notch again. */
  useEffect(() => {
    if (live && open) setOpen(false);
    if (live) setWanted(false);
  }, [live, open]);
  const hidden = !live && !open && !counting;

  // Trigger a short slide-up animation when returning from hidden.
  useEffect(() => {
    const wasHidden = prevHiddenRef.current;
    prevHiddenRef.current = hidden;
    if (!wasHidden || hidden) return;
    setRevealing(true);
    const id = window.setTimeout(() => setRevealing(false), 320);
    return () => window.clearTimeout(id);
  }, [hidden]);

  const barWidth = live ? BAR_WIDTH_LIVE : BAR_WIDTH_IDLE;
  const barMode = live ? "live" : "idle";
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

  // Reset drag state if the toolbar is hidden mid-drag so the drop-zone ghost clears.
  useEffect(() => {
    if (!hidden) return;
    const d = dragRef.current;
    if (d) {
      window.clearTimeout(d.still);
      dragRef.current = null;
    }
    setTilt(0);
    setDragging(false);
  }, [hidden]);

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

    /* The bar leans subtly into a fast sideways drag and rights itself
       when the pointer rests, so it feels carried rather than teleported. */
    d.tilt = Math.max(
      -1.25,
      Math.min(1.25, d.tilt * 0.6 + (e.clientX - d.lastX) * 0.1),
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
      ? "Step added"
      : captureConfirmed
        ? "Screenshot captured"
        : live
          ? "Recording"
          : "Recorder ready";

  /* TeachOnce's own pages keep the full view: no tab until a recording runs. */
  if (hidden && window.location.origin === DASHBOARD_ORIGIN) return null;

  return (
    <>
      {counting && (
        <div
          className="to-countdown"
          role="status"
          style={{ "--beat": `${BEAT_MS[countValue] ?? 800}ms` } as CSSProperties}
        >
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

      {/* Context Hint — shown only while recording and not hidden. */}
      {live && !counting && (
        <div className="to-context-hint">
          {missed ? (
            <>
              <strong>Not capturing your clicks or typing here.</strong>
              Press Stop, reload this page, then record again.
            </>
          ) : (
            <>
              <strong>Recording. Do your task as usual.</strong>
              Press New step at each new part, then Stop. Sensitive fields are hidden.
            </>
          )}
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

      <span className="to-sr" aria-live="polite" aria-atomic="true">
        {announcement}
      </span>

      {!counting && (hidden ? (
        <button
          type="button"
          className="to-show-notch"
          aria-label="Show TeachOnce toolbar"
          title="Show TeachOnce toolbar"
          onClick={() => setOpen(true)}
        >
          <svg
            className="to-notch-chevron"
            width="14"
            height="14"
            viewBox="0 0 16 16"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <path d="M4 10l4-4 4 4" />
          </svg>
        </button>
      ) : (
        <div
          className="to-root"
          data-moved={pos ? true : undefined}
          data-dragging={dragging || undefined}
          data-settling={settling || undefined}
          data-revealing={revealing || undefined}
          style={pos ? { left: pos.left, top: pos.top } : undefined}
        >
          <div
            className="to-bar"
            data-state={counting ? "inert" : live ? "live" : "idle"}
            data-mode={barMode}
            role="toolbar"
            aria-label="TeachOnce recorder"
            ref={barRef}
            onPointerDown={beginDrag}
            onPointerMove={moveDrag}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
          >
            <button
              type="button"
              className="to-grip"
              aria-label="Move toolbar. Arrow keys move it; Home or double-click puts it back at the top centre."
              title="Drag to move. Double-click to put it back."
              onDoubleClick={resetPos}
              onKeyDown={nudge}
            >
              <svg width="10" height="16" viewBox="0 0 10 16" fill="currentColor" aria-hidden="true">
                <circle cx="2.5" cy="3" r="1.25" />
                <circle cx="7.5" cy="3" r="1.25" />
                <circle cx="2.5" cy="8" r="1.25" />
                <circle cx="7.5" cy="8" r="1.25" />
                <circle cx="2.5" cy="13" r="1.25" />
                <circle cx="7.5" cy="13" r="1.25" />
              </svg>
            </button>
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
              className="to-action to-step"
              data-confirmed={phaseCutConfirmed || undefined}
              onClick={phaseCut}
              disabled={!live}
              title="Mark the start of a new step"
            >
              <Icon name={phaseCutConfirmed ? "check" : "scissors"} size={16} />
              <span>{phaseCutConfirmed ? "Step added" : "New step"}</span>
            </button>

            <button
              type="button"
              className="to-action to-shot"
              data-confirmed={captureConfirmed || undefined}
              data-failed={shotFailed || undefined}
              onClick={() => void capture()}
              disabled={!live}
              title={
                shotFailed
                  ? "Bring this tab to the front, then take the screenshot again."
                  : "Take a screenshot for the current step"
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
                    : live && state.captureCount > 0
                      ? `Screenshot · ${state.captureCount}`
                      : "Screenshot"}
              </span>
            </button>

            <button
              type="button"
              className="to-toggle"
              data-wanted={(wanted && !live) || undefined}
              data-live={live || undefined}
              onClick={live ? () => void stop() : () => void startWithCountdown()}
              disabled={counting}
              title={live ? "Stop recording and review" : "Start recording this task"}
            >
              <Icon name={live ? "stop" : "play"} size={14} />
              <span>{live ? "Stop" : "Record"}</span>
            </button>

            {!live && !counting && (
              <button
                type="button"
                className="to-hide to-help"
                aria-label="Show how TeachOnce works"
                title="How it works"
                onClick={() => setReplay(true)}
              >
                ?
              </button>
            )}

            {!live && (
            <button
              type="button"
              className="to-hide"
              aria-label="Hide TeachOnce toolbar"
              title="Hide toolbar to the bottom"
              onClick={() => setOpen(false)}
            >
              Hide
            </button>
          )}
          </div>
        </div>
      ))}

      {/* After the toolbar, so its frame is drawn on top of it. */}
      {open && !live && !counting && <TourCard replay={replay} onReplayed={replayed} />}
    </>
  );
}
