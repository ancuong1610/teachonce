import type { RecordedSession, RecorderState, SendState } from "@teachonce/shared";

import {
  CLEANED_SESSION_STORAGE_KEY,
  NOTICE_STORAGE_KEY,
  SEND_STATE_STORAGE_KEY,
  SESSION_STORAGE_KEY,
  STATE_STORAGE_KEY,
} from "./config";
import { IDLE_SEND_STATE } from "./sendFlow";
import { SEND_UNCONFIRMED_MESSAGE, STALE_SENDING_MS } from "./upload";

export interface StorageLike {
  get: (keys: string | string[]) => Promise<Record<string, unknown>>;
  set: (items: Record<string, unknown>) => Promise<void>;
  remove: (keys: string | string[]) => Promise<void>;
}

/**
 * Builds slim panel phases from a stored `RecordedSession`.
 * Screenshots stay inside `SESSION_STORAGE_KEY` only.
 */
export function buildPhasesFromSession(
  session: RecordedSession,
): RecorderState["phases"] {
  return session.phases.map((p, i) => {
    const next = session.phases[i + 1]?.at ?? session.endedAt;
    const shots = session.captures.filter((c) => c.phaseId === p.id);
    return {
      id: p.id,
      index: i + 1,
      title: p.title,
      captureCount: shots.length,
      durationMs: Math.max(0, next - p.at),
      // Store each screenshot once inside SESSION_STORAGE_KEY only.
      thumbs: [],
    };
  });
}

/**
 * Rebuilds `STATE_STORAGE_KEY` solely from what is currently stored in
 * `SESSION_STORAGE_KEY` (or `idleState` when none is stored). Optionally sets
 * or clears `NOTICE_STORAGE_KEY`.
 */
export async function rebuildStateFromStorage(
  storage: StorageLike,
  idleState: RecorderState,
  options: {
    notice?: string | null | ((hasSession: boolean) => string | null | undefined);
  } = {},
): Promise<{ state: RecorderState; hasSession: boolean }> {
  const store = await storage.get(SESSION_STORAGE_KEY);
  const raw = store[SESSION_STORAGE_KEY] as RecordedSession | undefined;
  const hasSession = Boolean(raw && raw.id);
  const nextState: RecorderState =
    hasSession && raw
      ? {
          ...idleState,
          phases: buildPhasesFromSession(raw),
          workflowName: raw.workflowName,
        }
      : idleState;

  const updates: Record<string, unknown> = {
    [STATE_STORAGE_KEY]: nextState,
  };
  let removeNotice = false;
  if ("notice" in options) {
    const resolved =
      typeof options.notice === "function"
        ? options.notice(hasSession)
        : options.notice;
    if (typeof resolved === "string") {
      updates[NOTICE_STORAGE_KEY] = resolved;
    } else if (resolved === null) {
      removeNotice = true;
    }
  }

  await storage.set(updates);
  if (removeNotice) {
    await storage.remove(NOTICE_STORAGE_KEY);
  }
  return { state: nextState, hasSession };
}

/**
 * Deletes the stored recording only when `sessionId` matches the stored raw
 * recording and no recording is currently running, then rebuilds panel state
 * from storage.
 */
export async function discardSessionFromStorage(
  storage: StorageLike,
  sessionId: string,
  idleState: RecorderState,
): Promise<{
  deleted: boolean;
  reason?: "running" | "mismatch";
  state: RecorderState;
}> {
  const store = await storage.get([
    SESSION_STORAGE_KEY,
    CLEANED_SESSION_STORAGE_KEY,
    STATE_STORAGE_KEY,
  ]);
  const currentState = store[STATE_STORAGE_KEY] as RecorderState | undefined;
  if (currentState && currentState.status !== "idle") {
    return { deleted: false, reason: "running", state: currentState };
  }

  const raw = store[SESSION_STORAGE_KEY] as RecordedSession | undefined;
  if (!sessionId || !raw || raw.id !== sessionId) {
    return {
      deleted: false,
      reason: "mismatch",
      state: currentState ?? idleState,
    };
  }

  const cleaned = store[CLEANED_SESSION_STORAGE_KEY] as RecordedSession | undefined;
  const toRemove: string[] = [SESSION_STORAGE_KEY];
  if (!cleaned || cleaned.id === sessionId) {
    toRemove.push(CLEANED_SESSION_STORAGE_KEY);
  }

  await storage.remove(toRemove);
  await storage.set({ [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE });
  const rebuilt = await rebuildStateFromStorage(storage, idleState, {
    notice: null,
  });
  return { deleted: true, state: rebuilt.state };
}

/**
 * Saves a newly stopped recording to storage.
 * Writes the raw session FIRST and alone: if storage rejects, the older
 * recording, its phases, cleaned copy, and send state are left untouched.
 */
export async function saveNewSessionToStorage(
  storage: StorageLike,
  session: RecordedSession,
  phases: RecorderState["phases"],
  idleState: RecorderState,
): Promise<void> {
  await storage.set({ [SESSION_STORAGE_KEY]: session });
  await storage.remove(CLEANED_SESSION_STORAGE_KEY);
  await storage.set({
    [STATE_STORAGE_KEY]: {
      ...idleState,
      phases,
      workflowName: session.workflowName,
    },
    [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE,
  });
}

/**
 * After a successful upload, deletes the raw recording ONLY when its id matches
 * `uploadedSessionId`, removes the cleaned copy, and resets recorder state so a
 * new recording can start (unless a newer recording has replaced the raw one).
 */
export async function clearSessionsAfterUploadInStorage(
  storage: StorageLike,
  uploadedSessionId: string,
  idleState: RecorderState,
): Promise<void> {
  const store = await storage.get([
    SESSION_STORAGE_KEY,
    CLEANED_SESSION_STORAGE_KEY,
  ]);
  const raw = store[SESSION_STORAGE_KEY] as RecordedSession | undefined;
  const cleaned = store[CLEANED_SESSION_STORAGE_KEY] as RecordedSession | undefined;

  const toRemove: string[] = [];
  if (!cleaned || cleaned.id === uploadedSessionId) {
    toRemove.push(CLEANED_SESSION_STORAGE_KEY);
  }
  const shouldDeleteRaw = Boolean(raw && raw.id === uploadedSessionId);
  if (shouldDeleteRaw) {
    toRemove.push(SESSION_STORAGE_KEY);
  }
  if (toRemove.length > 0) {
    await storage.remove(toRemove);
  }
  if (shouldDeleteRaw || !raw) {
    await storage.set({ [STATE_STORAGE_KEY]: idleState });
  }
}

/**
 * Turns a stuck `sending` state into `failed` with retry:
 * either on service worker startup (`force === true`) or when older than
 * `STALE_SENDING_MS` (upload timeout + 5 s).
 */
export function normalizeStaleSendingState(
  state: SendState | undefined,
  options: { now?: number; force?: boolean } = {},
): SendState | null {
  if (!state || state.phase !== "sending") return null;
  const now = options.now ?? Date.now();
  const isStale = options.force || now - state.startedAt > STALE_SENDING_MS;
  if (!isStale) return null;
  return {
    phase: "failed",
    sessionId: state.sessionId,
    reason: "timeout",
    error: SEND_UNCONFIRMED_MESSAGE,
  };
}
