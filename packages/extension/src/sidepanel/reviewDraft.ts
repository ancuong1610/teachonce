import type { CensorRegion } from "@teachonce/shared";

import { reviewDraftStorageKey } from "../config";

export interface ReviewDraft {
  workflowName?: string;
  taskDescription?: string;
  redactions: Record<string, CensorRegion[]>;
  removedLabels: string[];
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
  return draft;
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

/**
 * Merge and persist a partial update into a session's review draft.
 */
export async function patchReviewDraft(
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
 * Save redaction regions for a single capture inside a session's persisted draft.
 */
export async function saveCaptureRedactions(
  sessionId: string,
  captureId: string,
  regions: CensorRegion[],
): Promise<ReviewDraft> {
  const current = await loadReviewDraft(sessionId);
  const valid = regions.filter((r) => r.w > 0 && r.h > 0);
  const nextRedactions: Record<string, CensorRegion[]> = { ...current.redactions };
  if (valid.length > 0) {
    nextRedactions[captureId] = valid;
  } else {
    delete nextRedactions[captureId];
  }
  return patchReviewDraft(sessionId, { redactions: nextRedactions });
}

/**
 * Remove the persisted review draft for a session.
 */
export async function clearReviewDraft(sessionId: string): Promise<void> {
  if (!sessionId) return;
  await chrome.storage.local.remove(reviewDraftStorageKey(sessionId));
}
