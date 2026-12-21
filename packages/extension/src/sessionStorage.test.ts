import { describe, expect, it } from "vitest";
import type { RecordedSession, RecorderState } from "@teachonce/shared";

import {
  CLEANED_SESSION_STORAGE_KEY,
  NOTICE_STORAGE_KEY,
  SEND_STATE_STORAGE_KEY,
  SESSION_STORAGE_KEY,
  STATE_STORAGE_KEY,
} from "./config";
import {
  clearSessionsAfterUploadInStorage,
  discardSessionFromStorage,
  normalizeStaleSendingState,
  rebuildStateFromStorage,
  saveNewSessionToStorage,
  type StorageLike,
} from "./sessionStorage";
import { STALE_SENDING_MS } from "./upload";

const IDLE_STATE: RecorderState = {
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

function makeSession(id: string, title: string): RecordedSession {
  return {
    id,
    version: "1.0",
    workflowName: title,
    href: "https://example.com",
    startedAt: 1000,
    endedAt: 2000,
    events: [],
    phases: [{ id: `p-${id}`, at: 1000, title: `Phase of ${id}` }],
    captures: [],
    privacy: {
      maskAllInputs: true,
      maskTextClass: "rr-mask",
      blockClass: "rr-block",
      ignoreClass: "rr-ignore",
      collectFonts: false,
    },
  };
}

function makeMemoryStorage(initial: Record<string, unknown> = {}): {
  data: Record<string, unknown>;
  storage: StorageLike;
} {
  const data = { ...initial };
  const storage: StorageLike = {
    async get(keys) {
      const list = Array.isArray(keys) ? keys : [keys];
      const out: Record<string, unknown> = {};
      for (const k of list) {
        if (k in data) out[k] = data[k];
      }
      return out;
    },
    async set(items) {
      Object.assign(data, items);
    },
    async remove(keys) {
      const list = Array.isArray(keys) ? keys : [keys];
      for (const k of list) delete data[k];
    },
  };
  return { data, storage };
}

describe("sessionStorage helpers", () => {
  it("keeps older recording and phases untouched when storage.set rejects", async () => {
    const oldSession = makeSession("old-A", "Older task");
    const newSession = makeSession("new-B", "New task");
    const { data, storage } = makeMemoryStorage({
      [SESSION_STORAGE_KEY]: oldSession,
      [CLEANED_SESSION_STORAGE_KEY]: oldSession,
      [STATE_STORAGE_KEY]: {
        ...IDLE_STATE,
        workflowName: "Older task",
        phases: [{ id: "p-old-A", index: 1, title: "Old phase", captureCount: 0, durationMs: 1000, thumbs: [] }],
      },
      [SEND_STATE_STORAGE_KEY]: { phase: "failed", sessionId: "old-A", error: "old error" },
    });

    const failingStorage: StorageLike = {
      ...storage,
      async set() {
        throw new Error("QUOTA_BYTES quota exceeded");
      },
    };

    await expect(
      saveNewSessionToStorage(
        failingStorage,
        newSession,
        [{ id: "p-new-B", index: 1, title: "New phase", captureCount: 0, durationMs: 1000, thumbs: [] }],
        IDLE_STATE,
      ),
    ).rejects.toThrow("QUOTA_BYTES");

    expect((data[SESSION_STORAGE_KEY] as RecordedSession).id).toBe("old-A");
    expect((data[CLEANED_SESSION_STORAGE_KEY] as RecordedSession).id).toBe("old-A");
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases[0].title).toBe("Old phase");
    expect(data[SEND_STATE_STORAGE_KEY]).toEqual({
      phase: "failed",
      sessionId: "old-A",
      error: "old error",
    });
  });

  it("stale upload of recording A does not delete recording B", async () => {
    const recB = makeSession("rec-B", "Newer recording");
    const { data, storage } = makeMemoryStorage({
      [SESSION_STORAGE_KEY]: recB,
      [CLEANED_SESSION_STORAGE_KEY]: makeSession("rec-A", "Older recording"),
      [STATE_STORAGE_KEY]: {
        ...IDLE_STATE,
        workflowName: "Newer recording",
        phases: [{ id: "p-rec-B", index: 1, title: "Keep me", captureCount: 0, durationMs: 1000, thumbs: [] }],
      },
    });

    await clearSessionsAfterUploadInStorage(storage, "rec-A", IDLE_STATE);

    expect((data[SESSION_STORAGE_KEY] as RecordedSession).id).toBe("rec-B");
    expect(data[CLEANED_SESSION_STORAGE_KEY]).toBeUndefined();
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases[0].title).toBe("Keep me");
  });

  it("deletes matching raw recording and resets panel state on upload", async () => {
    const recA = makeSession("rec-A", "Uploaded recording");
    const { data, storage } = makeMemoryStorage({
      [SESSION_STORAGE_KEY]: recA,
      [CLEANED_SESSION_STORAGE_KEY]: recA,
      [STATE_STORAGE_KEY]: {
        ...IDLE_STATE,
        workflowName: "Uploaded recording",
        phases: [{ id: "p-rec-A", index: 1, title: "Done", captureCount: 0, durationMs: 1000, thumbs: [] }],
      },
    });

    await clearSessionsAfterUploadInStorage(storage, "rec-A", IDLE_STATE);

    expect(data[SESSION_STORAGE_KEY]).toBeUndefined();
    expect(data[CLEANED_SESSION_STORAGE_KEY]).toBeUndefined();
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases).toEqual([]);
  });

  it("turns stale sending state into failed with retry", () => {
    const sending = { phase: "sending" as const, sessionId: "s-1", startedAt: 1000 };
    expect(normalizeStaleSendingState(sending, { now: 1000 + STALE_SENDING_MS - 1 })).toBeNull();
    expect(normalizeStaleSendingState(sending, { now: 1000 + STALE_SENDING_MS + 1 })).toMatchObject({
      phase: "failed",
      sessionId: "s-1",
    });
    expect(normalizeStaleSendingState(sending, { force: true })).toMatchObject({
      phase: "failed",
      sessionId: "s-1",
    });
  });

  it("discard deletes only when sessionId matches stored recording", async () => {
    const recB = makeSession("rec-B", "Current recording");
    const { data, storage } = makeMemoryStorage({
      [SESSION_STORAGE_KEY]: recB,
      [CLEANED_SESSION_STORAGE_KEY]: recB,
      [STATE_STORAGE_KEY]: {
        ...IDLE_STATE,
        workflowName: "Current recording",
        phases: [{ id: "p-rec-B", index: 1, title: "Phase of rec-B", captureCount: 0, durationMs: 1000, thumbs: [] }],
      },
      [SEND_STATE_STORAGE_KEY]: { phase: "failed", sessionId: "rec-B", error: "err" },
    });

    const mismatch = await discardSessionFromStorage(storage, "rec-A", IDLE_STATE);
    expect(mismatch).toMatchObject({ deleted: false, reason: "mismatch" });
    expect((data[SESSION_STORAGE_KEY] as RecordedSession).id).toBe("rec-B");
    expect((data[CLEANED_SESSION_STORAGE_KEY] as RecordedSession).id).toBe("rec-B");
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases[0].title).toBe("Phase of rec-B");

    const matched = await discardSessionFromStorage(storage, "rec-B", IDLE_STATE);
    expect(matched.deleted).toBe(true);
    expect(data[SESSION_STORAGE_KEY]).toBeUndefined();
    expect(data[CLEANED_SESSION_STORAGE_KEY]).toBeUndefined();
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases).toEqual([]);
    expect(data[SEND_STATE_STORAGE_KEY]).toEqual({ phase: "idle" });
  });

  it("discard never touches a running recording", async () => {
    const recA = makeSession("rec-A", "Stored earlier");
    const runningState: RecorderState = {
      ...IDLE_STATE,
      status: "recording",
      workflowName: "Live recording",
      phases: [{ id: "live-p1", index: 1, title: "Live phase", captureCount: 0, durationMs: 500, thumbs: [] }],
    };
    const { data, storage } = makeMemoryStorage({
      [SESSION_STORAGE_KEY]: recA,
      [CLEANED_SESSION_STORAGE_KEY]: recA,
      [STATE_STORAGE_KEY]: runningState,
    });

    const res = await discardSessionFromStorage(storage, "rec-A", IDLE_STATE);
    expect(res).toMatchObject({ deleted: false, reason: "running" });
    expect((data[SESSION_STORAGE_KEY] as RecordedSession).id).toBe("rec-A");
    expect((data[STATE_STORAGE_KEY] as RecorderState).status).toBe("recording");
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases[0].title).toBe("Live phase");
  });

  it("rebuildStateFromStorage restores stored recording with notice or resets to idle", async () => {
    const oldSession = makeSession("old-1", "Earlier task");
    const { data, storage } = makeMemoryStorage({
      [SESSION_STORAGE_KEY]: oldSession,
      [STATE_STORAGE_KEY]: {
        ...IDLE_STATE,
        status: "recording",
        workflowName: "New interrupted",
        phases: [{ id: "new-p", index: 1, title: "New phase", captureCount: 0, durationMs: 100, thumbs: [] }],
      },
    });

    const restored = await rebuildStateFromStorage(storage, IDLE_STATE, {
      notice: (hasSession) =>
        hasSession ? "Restored earlier recording." : "No earlier recording.",
    });
    expect(restored.hasSession).toBe(true);
    expect((data[STATE_STORAGE_KEY] as RecorderState).status).toBe("idle");
    expect((data[STATE_STORAGE_KEY] as RecorderState).workflowName).toBe("Earlier task");
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases[0].title).toBe("Phase of old-1");
    expect(data[NOTICE_STORAGE_KEY]).toBe("Restored earlier recording.");

    await storage.remove(SESSION_STORAGE_KEY);
    const empty = await rebuildStateFromStorage(storage, IDLE_STATE, { notice: null });
    expect(empty.hasSession).toBe(false);
    expect((data[STATE_STORAGE_KEY] as RecorderState).phases).toEqual([]);
    expect(data[NOTICE_STORAGE_KEY]).toBeUndefined();
  });
});
