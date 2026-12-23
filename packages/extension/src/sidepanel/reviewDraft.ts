import {
  MAX_CAPTION_LENGTH,
  type CensorRegion,
  type PhaseMarker,
} from "@teachonce/shared";

import { reviewDraftStorageKey } from "../config";
import type { TimeRange } from "./reviewSteps";

export interface ReviewDraft {
  workflowName?: string;
  taskDescription?: string;
  redactions: Record<string, CensorRegion[]>;
  removedLabels: string[];
  /** What each screenshot means, by capture id. */
  captions?: Record<string, string>;
  /** Set once the user repairs the steps; replaces the recorded step list. */
  steps?: PhaseMarker[];
  /** Screenshots dragged into a step their time does not fall in: id → step id. */
  moved?: Record<string, string>;
  /** Times whose actions the user deleted with a step; never sent. */
  dropped?: TimeRange[];
}

export const EMPTY_REVIEW_DRAFT: ReviewDraft = {
  redactions: {},
  removedLabels: [],
};

function sanitizeRegions(raw: unknown): Record<string, CensorRegion[]> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const out: Record<string, CensorRegion[]> = {};
  for (const [captureId, list] of Object.entries(raw as Record<string, unknown>)) {
    if (!Array.isArray(list)) continue;
    const valid = list.filter(
      (r): r is CensorRegion =>
        Boolean(r) &&
        typeof r === "object" &&
        typeof (r as CensorRegion).id === "string" &&
        typeof (r as CensorRegion).x === "number" &&
        typeof (r as CensorRegion).y === "number" &&
        typeof (r as CensorRegion).w === "number" &&
        typeof (r as CensorRegion).h === "number" &&
        (r as CensorRegion).w > 0 &&
        (r as CensorRegion).h > 0,
    );
    if (valid.length > 0) out[captureId] = valid;
  }
  return out;
}

function sanitizeCaptions(raw: unknown): Record<string, string> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  return Object.fromEntries(
    Object.entries(raw as Record<string, unknown>).flatMap(([id, text]) =>
      typeof text === "string" && text ? [[id, text.slice(0, MAX_CAPTION_LENGTH)]] : [],
    ),
  );
}

function sanitizeSteps(raw: unknown): PhaseMarker[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const steps = raw.filter(
    (s): s is PhaseMarker =>
      typeof s?.id === "string" && typeof s.at === "number" && typeof s.title === "string",
  );
  return steps.length > 0 ? steps : undefined;
}

function sanitizeDraft(raw: unknown): ReviewDraft {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return { redactions: {}, removedLabels: [] };
  }
  const obj = raw as Record<string, unknown>;
  const removedLabels = Array.isArray(obj.removedLabels)
    ? [...new Set(obj.removedLabels.filter((x): x is string => typeof x === "string" && x.length > 0))]
    : [];
  const draft: ReviewDraft = {
    redactions: sanitizeRegions(obj.redactions),
    removedLabels,
  };
  if (typeof obj.workflowName === "string") draft.workflowName = obj.workflowName;
  if (typeof obj.taskDescription === "string") draft.taskDescription = obj.taskDescription;
  const captions = sanitizeCaptions(obj.captions);
  if (Object.keys(captions).length > 0) draft.captions = captions;
  const steps = sanitizeSteps(obj.steps);
  if (steps) draft.steps = steps;
  if (obj.moved && typeof obj.moved === "object") {
    const moved = Object.entries(obj.moved).filter(([, step]) => typeof step === "string");
    if (moved.length > 0) draft.moved = Object.fromEntries(moved) as Record<string, string>;
  }
  if (Array.isArray(obj.dropped)) {
    const dropped = (obj.dropped as TimeRange[]).filter(
      (r) => typeof r?.from === "number" && typeof r.to === "number",
    );
    if (dropped.length > 0) draft.dropped = dropped;
  }
  return draft;
}

const draftLocks = new Map<string, Promise<unknown>>();

function hasNavigatorLocks(): boolean {
  return (
    typeof navigator !== "undefined" &&
    Boolean(navigator.locks) &&
    typeof navigator.locks.request === "function"
  );
}

/**
 * Serialize reviewDraft read-modify-write operations per session across the
 * side panel and layer pages using `navigator.locks`, falling back to an
 * in-memory promise queue when unavailable (e.g. Node/vitest).
 */
async function withDraftLock<T>(
  sessionId: string,
  fn: () => Promise<T>,
): Promise<T> {
  if (!sessionId) return fn();
  if (hasNavigatorLocks()) {
    return navigator.locks.request(`teachonce:review-draft:${sessionId}`, fn);
  }
  const previous = draftLocks.get(sessionId) ?? Promise.resolve();
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const chained = previous.then(() => gate, () => gate);
  draftLocks.set(sessionId, chained);
  await previous.catch(() => undefined);
  try {
    return await fn();
  } finally {
    release();
    if (draftLocks.get(sessionId) === chained) {
      draftLocks.delete(sessionId);
    }
  }
}

/**
 * Load persisted review draft (name, note, redactions, removed labels) for a session.
 */
export async function loadReviewDraft(sessionId: string): Promise<ReviewDraft> {
  if (!sessionId) return { redactions: {}, removedLabels: [] };
  const key = reviewDraftStorageKey(sessionId);
  const store = await chrome.storage.local.get(key);
  return sanitizeDraft(store[key]);
}

async function patchReviewDraftUnlocked(
  sessionId: string,
  patch: Partial<ReviewDraft>,
): Promise<ReviewDraft> {
  const key = reviewDraftStorageKey(sessionId);
  const current = await loadReviewDraft(sessionId);
  const next: ReviewDraft = {
    ...current,
    ...patch,
    redactions:
      patch.redactions !== undefined ? sanitizeRegions(patch.redactions) : current.redactions,
    removedLabels:
      patch.removedLabels !== undefined
        ? [...new Set(patch.removedLabels.filter((x) => typeof x === "string" && x.length > 0))]
        : current.removedLabels,
  };
  await chrome.storage.local.set({ [key]: next });
  return next;
}

/**
 * Merge and persist a partial update into a session's review draft.
 */
export async function patchReviewDraft(
  sessionId: string,
  patch: Partial<ReviewDraft>,
): Promise<ReviewDraft> {
  return withDraftLock(sessionId, () => patchReviewDraftUnlocked(sessionId, patch));
}

/**
 * Save redaction regions for a single capture inside a session's persisted draft.
 */
export async function saveCaptureRedactions(
  sessionId: string,
  captureId: string,
  regions: CensorRegion[],
): Promise<ReviewDraft> {
  return withDraftLock(sessionId, async () => {
    const current = await loadReviewDraft(sessionId);
    const valid = regions.filter((r) => r.w > 0 && r.h > 0);
    const nextRedactions: Record<string, CensorRegion[]> = { ...current.redactions };
    if (valid.length > 0) {
      nextRedactions[captureId] = valid;
    } else {
      delete nextRedactions[captureId];
    }
    return patchReviewDraftUnlocked(sessionId, { redactions: nextRedactions });
  });
}

/** Save what one screenshot means. An empty text removes it. */
export async function saveCaptureCaption(
  sessionId: string,
  captureId: string,
  text: string,
): Promise<ReviewDraft> {
  return withDraftLock(sessionId, async () => {
    const current = await loadReviewDraft(sessionId);
    const captions = { ...current.captions };
    if (text) captions[captureId] = text.slice(0, MAX_CAPTION_LENGTH);
    else delete captions[captureId];
    return patchReviewDraftUnlocked(sessionId, { captions });
  });
}

/** Keep a rename when the steps were edited (the recorded list no longer applies). */
export async function renameDraftStep(
  sessionId: string,
  stepId: string,
  title: string,
): Promise<void> {
  await withDraftLock(sessionId, async () => {
    const { steps } = await loadReviewDraft(sessionId);
    if (!steps) return;
    await patchReviewDraftUnlocked(sessionId, {
      steps: steps.map((s) => (s.id === stepId ? { ...s, title } : s)),
    });
  });
}

/**
 * Remove the persisted review draft for a session.
 */
export async function clearReviewDraft(sessionId: string): Promise<void> {
  if (!sessionId) return;
  await withDraftLock(sessionId, async () => {
    await chrome.storage.local.remove(reviewDraftStorageKey(sessionId));
  });
}
