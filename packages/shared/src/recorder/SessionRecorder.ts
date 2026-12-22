import { record } from "rrweb";

import type {
  CaptureMarker,
  LivePhase,
  PhaseMarker,
  RecordedSession,
  RecorderPrivacyOptions,
  RecorderState,
} from "../types";

/**
 * Privacy defaults applied to every session. Documented in the repo CLAUDE.md —
 * these MUST NOT be weakened.
 */
export const PRIVACY_DEFAULTS: RecorderPrivacyOptions = {
  maskAllInputs: true,
  maskTextClass: "rr-mask",
  blockClass: "rr-block",
  ignoreClass: "rr-ignore",
  collectFonts: false,
};

/**
 * Returns true if the given element is a password input (including inputs
 * whose type was previously "password" and flagged by rrweb with
 * `data-rr-is-password`).
 */
export function isPasswordInput(element: HTMLElement | null | undefined): boolean {
  if (!element || element.tagName?.toLowerCase() !== "input") return false;
  const input = element as HTMLInputElement;
  return (
    input.type?.toLowerCase() === "password" ||
    input.getAttribute?.("type")?.toLowerCase() === "password" ||
    Boolean(input.hasAttribute?.("data-rr-is-password"))
  );
}

/**
 * Custom rrweb `maskInputFn`. Password inputs are blanked completely so even
 * their length is never leaked as asterisks. All other inputs remain masked
 * with asterisks, preserving `maskAllInputs: true`.
 */
export function maskInputFn(text: string, element: HTMLElement): string {
  if (isPasswordInput(element)) return "";
  return "*".repeat(text.length);
}

type Listener = (state: RecorderState) => void;

const uid = () => Math.random().toString(36).slice(2, 10);

/** Motion/Feedback on page 01 (7:129). */
const CONFIRM_MS = 1200;
/** Motion/Countdown on page 01 (7:129); Record Countdown 30:98 uses the same. */
const COUNTDOWN_MS = 700;

/**
 * Thin wrapper around `rrweb.record` that also tracks user-marked phase
 * boundaries and evidence captures, and exposes a subscribable status.
 *
 * Framework-agnostic: no DOM or React dependency beyond rrweb itself, so it can
 * run inside an extension content script or a plain page.
 */
export class SessionRecorder {
  private stopFn: (() => void) | undefined;
  private events: unknown[] = [];
  private phases: PhaseMarker[] = [];
  private captures: CaptureMarker[] = [];
  private listeners = new Set<Listener>();
  private startedAt: number | null = null;
  private countdownValue = 0;
  private countdownLabel = "";
  private countdownToken = 0;
  private status: RecorderState["status"] = "idle";
  private workflowName = "Untitled task";
  private confirmToken = 0;

  constructor(private readonly privacy: RecorderPrivacyOptions = PRIVACY_DEFAULTS) {}

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    listener(this.snapshot());
    return () => this.listeners.delete(listener);
  }

  getState(): RecorderState {
    return this.snapshot();
  }

  start(workflowName?: string): void {
    if (this.stopFn) return;
    if (workflowName) this.workflowName = workflowName;
    this.events = [];
    this.phases = [{ id: uid(), at: Date.now(), title: "Open the first screen" }];
    this.captures = [];
    this.startedAt = Date.now();
    this.status = "recording";

    this.stopFn = record({
      emit: (event) => {
        this.events.push(event);
        this.emit();
      },
      maskAllInputs: this.privacy.maskAllInputs,
      maskInputFn,
      maskTextClass: this.privacy.maskTextClass,
      blockClass: this.privacy.blockClass,
      ignoreClass: this.privacy.ignoreClass,
      collectFonts: this.privacy.collectFonts,
      recordCanvas: false,
    });
    this.emit();
  }

  /** Split the recording: everything after this point is a new business phase. */
  markPhaseCut(title?: string): void {
    if (this.status === "idle") return;
    const marker: PhaseMarker = {
      id: uid(),
      at: Date.now(),
      title: title ?? `Phase ${this.phases.length + 1}`,
    };
    this.phases.push(marker);
    record.addCustomEvent("teachonce-phase-cut", { id: marker.id, title: marker.title });
    /* 27:92 — Phase Cut confirms in place with the same treatment and the same
       1200 ms window as Capture (27:74). One feedback pattern, two buttons. */
    this.flashConfirm("phasecut-confirmed");
  }

  /** Rename a phase (from the side panel). */
  renamePhase(id: string, title: string): void {
    const phase = this.phases.find((p) => p.id === id);
    if (!phase) return;
    phase.title = title;
    this.emit();
  }

  /** Request a redacted evidence screenshot for the current phase. */
  markCapture(thumb: string): void {
    if (this.status === "idle") return;
    const current = this.phases[this.phases.length - 1];
    const marker: CaptureMarker = {
      id: uid(),
      at: Date.now(),
      phaseId: current?.id ?? "",
      thumb,
    };
    this.captures.push(marker);
    record.addCustomEvent("teachonce-capture", { id: marker.id, phaseId: marker.phaseId });
    this.flashConfirm("capture-confirmed");
  }

  /** Hold a confirmation state for the feedback window, then fall back. */
  private flashConfirm(state: "capture-confirmed" | "phasecut-confirmed"): void {
    this.confirmToken += 1;
    const token = this.confirmToken;
    this.status = state;
    this.emit();
    window.setTimeout(() => {
      if (token !== this.confirmToken) return;
      if (this.status === state) {
        this.status = this.stopFn ? "recording" : "idle";
        this.emit();
      }
    }, CONFIRM_MS);
  }

  /** Show the "3… 2… 1…" countdown before re-recording a phase. */
  async runCountdown(from = 3, label = ""): Promise<boolean> {
    const token = ++this.countdownToken;
    this.status = "countdown";
    this.countdownLabel = label;
    for (let n = from; n >= 1; n -= 1) {
      if (token !== this.countdownToken) return false; // cancelled
      this.countdownValue = n;
      this.emit();
      await wait(COUNTDOWN_MS);
    }
    if (token !== this.countdownToken) return false;
    this.countdownValue = 0;
    this.countdownLabel = "";
    this.status = this.stopFn ? "recording" : "idle";
    this.emit();
    return true;
  }

  cancelCountdown(): void {
    this.countdownToken += 1;
    this.countdownValue = 0;
    this.countdownLabel = "";
    this.status = this.stopFn ? "recording" : "idle";
    this.emit();
  }

  stop(): RecordedSession {
    this.stopFn?.();
    this.stopFn = undefined;
    this.status = "idle";
    const session: RecordedSession = {
      id: uid(),
      version: "1.0",
      workflowName: this.workflowName,
      href: typeof location !== "undefined" ? location.href : "",
      startedAt: this.startedAt ?? Date.now(),
      endedAt: Date.now(),
      events: this.events,
      phases: this.phases,
      captures: this.captures,
      privacy: this.privacy,
    };
    this.emit();
    return session;
  }

  dispose(): void {
    this.stopFn?.();
    this.stopFn = undefined;
    this.listeners.clear();
  }

  private livePhases(): LivePhase[] {
    const end = Date.now();
    return this.phases.map((p, i) => {
      const next = this.phases[i + 1]?.at ?? end;
      const shots = this.captures.filter((c) => c.phaseId === p.id);
      return {
        id: p.id,
        index: i + 1,
        title: p.title,
        captureCount: shots.length,
        durationMs: Math.max(0, next - p.at),
        thumbs: shots.map((s) => s.thumb),
      };
    });
  }

  private snapshot(): RecorderState {
    return {
      status: this.status,
      eventCount: this.events.length,
      phaseCount: this.phases.length,
      captureCount: this.captures.length,
      startedAt: this.startedAt,
      countdownValue: this.countdownValue,
      countdownLabel: this.countdownLabel,
      phases: this.livePhases(),
      activePhaseId: this.phases[this.phases.length - 1]?.id ?? null,
      workflowName: this.workflowName,
    };
  }

  private emit(): void {
    const snap = this.snapshot();
    this.listeners.forEach((l) => l(snap));
  }
}

function wait(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}
