/*
 * Shared front-end types.
 *
 * `WorkflowSpecification` mirrors the versioned contract in CONTRIBUTING.md that the
 * recorder, editor, AI agents and the n8n adapter all speak. Keep it in sync with that
 * document; a schema change there is a breaking change here.
 */

export type WorkflowTriggerType = "email_received" | "schedule" | "manual";

export interface WorkflowTrigger {
  type: WorkflowTriggerType;
  /** Human-readable cadence, e.g. "Daily · 09:00". */
  label?: string;
}

export interface WorkflowStepSpec {
  type: string;
  source?: string;
  field?: string;
  requiresApproval?: boolean;
  [key: string]: unknown;
}

export interface WorkflowSpecification {
  name: string;
  goal: string;
  trigger: WorkflowTrigger;
  steps: WorkflowStepSpec[];
  /** Contract version; bumped on any breaking schema change. */
  version?: string;
}

/* --- App-level view models (front-end only, backed by mocks for now) --- */

export type WorkflowStatus = "running" | "active" | "paused" | "stopped" | "failed" | "draft";

export interface WorkflowRun {
  id: string;
  startedAt: string;
  outcome: "success" | "failed" | "running";
  summary: string;
  duration?: string;
  hasEvidence?: boolean;
}

export interface WorkflowStepView {
  id: string;
  index: number;
  title: string;
  caption: string;
  state: "done" | "current" | "upcoming";
}

/** Why the last run stopped, for Run Failure Banner 160:1568. */
export interface WorkflowFailure {
  title: string;
  description: string;
}

export interface Workflow {
  id: string;
  name: string;
  description: string;
  icon: "user-plus" | "table" | "mail" | "bot";
  status: WorkflowStatus;
  triggerLabel: string;
  lastRunLabel: string;
  successRate: number;
  spec: WorkflowSpecification;
  steps: WorkflowStepView[];
  currentStepIndex: number;
  currentStepDetail: string;
  runs: WorkflowRun[];
  /** Present only when the workflow needs a human to look at it. */
  failure?: WorkflowFailure;
}

/* --- Recorder overlay (browser extension) --- */

/**
 * Visual state of the injected overlay toolbar — Figma Recorder Toolbar 27:146.
 *
 * The set has eight variants; only four are distinct runtime states. The other
 * four are pure CSS:
 *   Start Hover 27:20 / Start Pressed 27:38 -> :hover / :active while idle
 *   Stop Hover  27:110                      -> :hover while live
 *   Inert       27:128                      -> the toolbar during "countdown",
 *                                              which renders above the scrim
 */
export type OverlayStatus =
  | "idle"
  | "countdown"
  | "recording"
  | "capture-confirmed"
  | "phasecut-confirmed";

/**
 * Phase Review Sidebar — Figma 36:237.
 *
 * Six variants: Reviewing 36:53 · Ready 36:107 · Sending 36:172 ·
 * Failed 147:383 · Sent 148:407 · Re-recording 149:1009.
 *
 * The set draws no live-recording frame, yet a recording can be running while
 * the panel is open and Stop has to stay reachable. The panel therefore carries
 * one runtime key beyond this union; see FOOTER in SidePanel.tsx.
 */
export type SidebarState =
  | "reviewing"
  | "ready"
  | "sending"
  | "failed"
  | "sent"
  | "re-recording";

/** Backwards-compatible alias used by the toolbar component. */
export type RecorderStatus = Exclude<OverlayStatus, "idle">;

/** A phase as it stands mid-recording, for the side panel / toolbar to render. */
export interface LivePhase {
  id: string;
  index: number;
  title: string;
  captureCount: number;
  durationMs: number;
  /** data-URI thumbnails, newest last. Empty when persisted in extension storage state (read from session instead). */
  thumbs: string[];
  /** Evidence for this phase has had a redaction burned into it. */
  redacted?: boolean;
}

export interface RecorderState {
  status: OverlayStatus;
  /** rrweb events captured so far. */
  eventCount: number;
  /** phase-cut markers so far. */
  phaseCount: number;
  /** capture markers so far. */
  captureCount: number;
  startedAt: number | null;
  /** current value while `status === "countdown"`, otherwise 0. */
  countdownValue: number;
  /** label shown under the countdown number, e.g. "Phase 1 · Open member list". */
  countdownLabel: string;
  /** phases so far, in order. */
  phases: LivePhase[];
  /** id of the phase currently being recorded into. */
  activePhaseId: string | null;
  workflowName: string;
  /** Unique host names of documents included in this recording. */
  hosts?: string[];
}

export interface RecordingStreamMeta {
  streamId: string;
  tabId: number;
  frameId: number;
  /** Top-page origin (`scheme://host[:port]`). */
  topOrigin: string;
  /** Host name of topOrigin, shown in the side panel. */
  host: string;
  /** True if the user made a trusted click or input in this document. */
  interacted: boolean;
  startedAt: number;
}

export interface RecordingStream {
  meta: RecordingStreamMeta;
  events: unknown[];
}

export interface CaptureFrameMetadata {
  tabId: number;
  /** Top-frame viewport dimensions at capture time, if known. */
  viewport?: { width: number; height: number } | null;
}

/** A phase boundary the user marked with "Phase Cut" during recording. */
export interface PhaseMarker {
  id: string;
  /** rrweb event timestamp (ms) where the phase begins. */
  at: number;
  title: string;
}

/** An evidence screenshot the user requested with "Capture". */
export interface CaptureMarker {
  id: string;
  at: number;
  phaseId: string;
  /** data-URI thumbnail (redacted). */
  thumb: string;
  /** The user's own words on what this picture means in its step. */
  caption?: string;
}

/** A rectangular redaction region stored as fractions (0..1) of the image. */
export interface CensorRegion {
  id: string;
  /** All four are fractions of the displayed image, 0..1. */
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Maximum allowed length for `SessionReview.taskDescription`. */
export const MAX_TASK_DESCRIPTION_LENGTH = 1000;
export const MAX_CAPTION_LENGTH = 200;

/** User review confirmation agreed with the back end. */
export interface SessionReview {
  approved: true;
  allowedForAI: true;
  taskDescription?: string;
  /** Unix epoch timestamp (ms) set when the user clicks Send on the review page. */
  reviewedAt: number;
}

/**
 * The handoff payload written by the extension and sent to the back end after
 * explicit user review. `events` is the rrweb stream (cleaned to an allowlist
 * before leaving the browser).
 */
export interface RecordedSession {
  id: string;
  version: "1.0";
  workflowName: string;
  href: string;
  startedAt: number;
  endedAt: number;
  events: unknown[];
  phases: PhaseMarker[];
  captures: CaptureMarker[];
  privacy: RecorderPrivacyOptions;
  /** Present only after the user explicitly reviews and approves sending. */
  review?: SessionReview;
}

export type UploadFailureReason =
  | "http"
  | "network"
  | "timeout"
  | "invalid_response"
  | "not_reviewed"
  | "session_mismatch";

export type SendState =
  | { phase: "idle" }
  | { phase: "sending"; sessionId: string; startedAt: number }
  | {
      phase: "sent";
      sessionId: string;
      handoffUrl: string;
      outcome: { kind: "uploaded"; recordingId: string };
      /** The library tab could not be opened, so nothing has made the draft yet. */
      libraryNotOpened?: boolean;
    }
  | {
      phase: "failed";
      sessionId?: string;
      reason?: UploadFailureReason;
      status?: number;
      error: string;
    };

export interface RecorderPrivacyOptions {
  maskAllInputs: boolean;
  maskTextClass: string;
  blockClass: string;
  ignoreClass: string;
  collectFonts: boolean;
}

/* --- Extension messaging (background <-> content <-> popup) --- */

export type ExtensionMessage =
  | { type: "TEACHONCE_START"; workflowName?: string }
  | { type: "TEACHONCE_SHOW_TOOLBAR" }
  /* The tour shows where the panel lives, then puts it away. */
  /* A page whose toolbar just mounted asks whether it should show. */
  | { type: "TEACHONCE_TOOLBAR_READY" }
  | { type: "TEACHONCE_CHECK_CAPTURE" }
  | { type: "TEACHONCE_OPEN_PANEL" }
  | { type: "TEACHONCE_CLOSE_PANEL" }
  | { type: "TEACHONCE_STOP" }
  | { type: "TEACHONCE_PHASE_CUT" }
  | { type: "TEACHONCE_CAPTURE" }
  | { type: "TEACHONCE_AUTO_CAPTURE_HINT"; trigger: "click" | "enter" }
  | { type: "TEACHONCE_RENAME_PHASE"; id: string; title: string }
  | { type: "TEACHONCE_UPLOAD_SESSION"; sessionId: string }
  | { type: "TEACHONCE_QUERY_STATE" }
  | { type: "TEACHONCE_QUERY_RECORDING" }
  | {
      type: "TEACHONCE_RECORDING_STARTED";
      recordingId: string;
      workflowName: string;
      startedAt: number;
    }
  | { type: "TEACHONCE_RECORDING_STOPPED"; recordingId: string }
  | {
      type: "TEACHONCE_STREAM_BATCH";
      recordingId: string;
      streamId: string;
      seq: number;
      events: unknown[];
      interacted: boolean;
      topOrigin: string;
      startedAt: number;
    }
  | { type: "TEACHONCE_DISCARD_RECORDING"; sessionId: string }
  /** Success toast 136:723 — a sentence the overlay shows and then drops. */
  | { type: "TEACHONCE_TOAST"; text: string };

/* --- Phase review --- */

export interface PhaseEvidence {
  id: string;
  /** data-URI or asset path for the redacted screenshot thumbnail. */
  thumb: string;
  redacted: boolean;
}

export interface RecordedPhase {
  id: string;
  index: number;
  title: string;
  durationLabel: string;
  imageCount: number;
  evidence: PhaseEvidence[];
  redactionsApplied: boolean;
}

export interface PhaseReviewSession {
  workflowName: string;
  phases: RecordedPhase[];
  totalImages: number;
  totalDurationLabel: string;
}

/* --- Test lab --- */

export interface TestStep {
  id: string;
  index: number;
  title: string;
  kind: string;
  state: "passed" | "current" | "upcoming";
}

export interface TestActivityEntry {
  id: string;
  time: string;
  title: string;
  detail: string;
  level: "success" | "progress" | "info";
}

export interface TestLabSession {
  workflowName: string;
  environmentLabel: string;
  connected: boolean;
  steps: TestStep[];
  checkedCount: number;
  sandboxUrl: string;
  sampleData: { name: string; email: string; role: string; workspace: string };
  roleOptions: string[];
  workspaceOptions: string[];
  activity: TestActivityEntry[];
  consoleLines: string[];
}
