import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DASHBOARD_ORIGIN, SEND_STATE_STORAGE_KEY, STATE_STORAGE_KEY } from "./config";

function deferred<T = unknown>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

type MsgListener = (
  msg: unknown,
  sender: chrome.runtime.MessageSender,
  sendResponse: (res?: unknown) => void,
) => boolean;

type AlarmListener = (alarm: { name: string }) => void;

interface MockEnv {
  storage: Record<string, unknown>;
  activeRec: Record<string, unknown> | undefined;
  stoppedRec: Record<string, unknown> | undefined;
  onMessage: MsgListener;
  onAlarm: AlarmListener;
  sendMessageToTab: ReturnType<typeof vi.fn>;
  appendStreamBatch: ReturnType<typeof vi.fn>;
  deleteRecording: ReturnType<typeof vi.fn>;
  createRecording: ReturnType<typeof vi.fn>;
  updateRecording: ReturnType<typeof vi.fn>;
  getActiveRecording: ReturnType<typeof vi.fn>;
  storageGet: ReturnType<typeof vi.fn>;
  storageSet: ReturnType<typeof vi.fn>;
  tabsQuery: ReturnType<typeof vi.fn>;
  executeScript: ReturnType<typeof vi.fn>;
}

async function setupBackground(opts?: {
  initialStorage?: Record<string, unknown>;
  activeRec?: Record<string, unknown>;
  blockStartupGet?: Promise<void>;
  openTabs?: Array<{ id: number; url: string }>;
}): Promise<MockEnv> {
  vi.resetModules();

  const storage: Record<string, unknown> = { ...(opts?.initialStorage ?? {}) };
  let activeRec: Record<string, unknown> | undefined = opts?.activeRec;
  let stoppedRec: Record<string, unknown> | undefined;

  let msgListener: MsgListener | null = null;
  let alarmListener: AlarmListener | null = null;

  let firstGet = true;
  const storageGet = vi.fn(async (keys?: string | string[] | null) => {
    if (firstGet && opts?.blockStartupGet) {
      firstGet = false;
      await opts.blockStartupGet;
    }
    if (!keys) return { ...storage };
    const list = Array.isArray(keys) ? keys : [keys];
    const out: Record<string, unknown> = {};
    for (const k of list) {
      if (k in storage) out[k] = storage[k];
    }
    return out;
  });

  const storageSet = vi.fn(async (items: Record<string, unknown>) => {
    Object.assign(storage, items);
  });

  const storageRemove = vi.fn(async (keys: string | string[]) => {
    for (const k of Array.isArray(keys) ? keys : [keys]) {
      delete storage[k];
    }
  });

  const sendMessageToTab = vi.fn(async () => ({ ok: true }));
  const tabsQuery = vi.fn(async () => opts?.openTabs ?? [{ id: 1, url: "https://app.test/" }]);
  const executeScript = vi.fn(async () => []);

  vi.stubGlobal("chrome", {
    storage: {
      local: {
        get: storageGet,
        set: storageSet,
        remove: storageRemove,
      },
    },
    alarms: {
      create: vi.fn(),
      clear: vi.fn(),
      onAlarm: {
        addListener: (fn: AlarmListener) => {
          alarmListener = fn;
        },
      },
    },
    runtime: {
      getManifest: () => ({ content_scripts: [{ js: ["content.js"] }] }),
      getURL: (p: string) => `chrome-extension://ext/${p}`,
      onInstalled: { addListener: vi.fn() },
      onMessage: {
        addListener: (fn: MsgListener) => {
          msgListener = fn;
        },
      },
      sendMessage: vi.fn(async () => undefined),
    },
    tabs: {
      query: tabsQuery,
      sendMessage: sendMessageToTab,
      create: vi.fn(),
      get: vi.fn(),
      captureVisibleTab: vi.fn(),
    },
    windows: { get: vi.fn() },
    scripting: { executeScript },
    sidePanel: { setPanelBehavior: vi.fn(async () => undefined) },
  });

  const appendStreamBatch = vi.fn(async () => ({
    accepted: true,
    status: "ok" as const,
    rawBytes: 10,
    eventCount: 1,
    hosts: ["app.test"],
    hitSizeLimit: false,
    hitDurationLimit: false,
  }));

  const createRecording = vi.fn(async (rec: Record<string, unknown>) => {
    activeRec = rec;
  });

  const updateRecording = vi.fn(async (id: string, updater: (r: Record<string, unknown>) => Record<string, unknown> | void) => {
    if (activeRec && activeRec.id === id) {
      const next = updater(activeRec) ?? activeRec;
      if (next.status === "stopped") {
        stoppedRec = next;
        activeRec = undefined;
      } else {
        activeRec = next;
      }
      return next;
    }
    return undefined;
  });

  const getActiveRecording = vi.fn(async () => activeRec);
  const deleteRecording = vi.fn(async () => undefined);

  vi.doMock("./recordingDb", () => ({
    MAX_RECORDING_DURATION_MS: 60 * 60 * 1000,
    addCapture: vi.fn(async () => undefined),
    appendStreamBatch,
    createRecording,
    deleteOtherRecordings: vi.fn(async () => undefined),
    deleteRecording,
    getActiveRecording,
    getLatestStoppedRecording: vi.fn(async () => stoppedRec),
    listCaptures: vi.fn(async () => []),
    listStreamMetas: vi.fn(async () => []),
    pruneNonInteractedStreams: vi.fn(async () => []),
    updateRecording,
  }));

  await import("./background");

  if (!msgListener || !alarmListener) {
    throw new Error("background.ts did not register listeners");
  }

  return {
    storage,
    get activeRec() {
      return activeRec;
    },
    get stoppedRec() {
      return stoppedRec;
    },
    onMessage: msgListener,
    onAlarm: alarmListener,
    sendMessageToTab,
    appendStreamBatch,
    deleteRecording,
    createRecording,
    updateRecording,
    getActiveRecording,
    storageGet,
    storageSet,
    tabsQuery,
    executeScript,
  };
}

function sendRuntime(
  env: MockEnv,
  msg: unknown,
  sender: Partial<chrome.runtime.MessageSender> = {},
): Promise<unknown> {
  return new Promise((resolve) => {
    const isAsync = env.onMessage(msg, sender as chrome.runtime.MessageSender, resolve);
    if (!isAsync) resolve(undefined);
  });
}

function makeActiveRec(id = "rec-1") {
  return {
    id,
    version: "1.0",
    workflowName: "Test task",
    href: "",
    status: "recording",
    startedAt: Date.now() - 1000,
    endedAt: null,
    phases: [{ id: "p1", at: Date.now() - 1000, title: "Phase 1" }],
    customEvents: [],
    rawBytes: 10,
    eventCount: 1,
    batchWarnings: [],
    privacy: {
      maskAllInputs: true,
      maskTextClass: "rr-mask",
      blockClass: "rr-block",
      ignoreClass: "rr-ignore",
      collectFonts: false,
    },
  };
}

beforeEach(() => {
  vi.useRealTimers();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.doUnmock("./recordingDb");
});

describe("background audit fixes", () => {
  it("finding 3: size limit replies to TEACHONCE_STREAM_BATCH before stopRecording finishes waiting on frames", async () => {
    const rec = makeActiveRec("rec-size");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const frameStopGate = deferred<{ ok: boolean }>();
    env.sendMessageToTab.mockImplementation(() => frameStopGate.promise);
    env.appendStreamBatch.mockResolvedValueOnce({
      accepted: true,
      status: "ok",
      rawBytes: 201 * 1024 * 1024,
      eventCount: 2,
      hosts: ["app.test"],
      hitSizeLimit: true,
      hitDurationLimit: false,
    });

    const batchRes = await sendRuntime(
      env,
      {
        type: "TEACHONCE_STREAM_BATCH",
        recordingId: rec.id,
        streamId: "s1",
        seq: 0,
        events: [{ type: 3 }],
        interacted: true,
        topOrigin: "https://app.test",
        startedAt: rec.startedAt,
      },
      { tab: { id: 1, url: "https://app.test/" } as chrome.tabs.Tab, frameId: 0 },
    );

    // Must reply immediately while stopRecording is still waiting on the frame.
    expect(batchRes).toEqual({ accepted: true, status: "ok" });
    await vi.waitFor(() => expect(env.sendMessageToTab).toHaveBeenCalled());

    frameStopGate.resolve({ ok: true });
    await vi.waitFor(() => {
      const state = env.storage[STATE_STORAGE_KEY] as { status?: string } | undefined;
      expect(state?.status).toBe("idle");
    });
  });

  it("finding 4: startup recovery does not mark a fresh running upload as failed", async () => {
    const freshSending = {
      phase: "sending",
      sessionId: "rec-upload",
      startedAt: Date.now(),
    };
    const env = await setupBackground({
      initialStorage: { [SEND_STATE_STORAGE_KEY]: freshSending },
    });

    const state = await sendRuntime(env, { type: "TEACHONCE_QUERY_STATE" });
    expect(state).toMatchObject({ status: "idle" });
    expect(env.storage[SEND_STATE_STORAGE_KEY]).toEqual(freshSending);
  });

  it("finding 4: handlers await startupReady before reading state", async () => {
    const startupGate = deferred<void>();
    const env = await setupBackground({
      blockStartupGet: startupGate.promise,
      activeRec: makeActiveRec("rec-wake"),
    });

    let queryResolved = false;
    const queryPromise = sendRuntime(env, { type: "TEACHONCE_QUERY_RECORDING" }).then((r) => {
      queryResolved = true;
      return r;
    });

    await new Promise((r) => setTimeout(r, 20));
    expect(queryResolved).toBe(false);

    startupGate.resolve();
    const res = await queryPromise;
    expect(res).toMatchObject({ active: true, recordingId: "rec-wake" });
  });

  it("finding 6: TEACHONCE_QUERY_RECORDING answers inactive while stop is running, and stop broadcasts to unknown iframes", async () => {
    const rec = makeActiveRec("rec-stop-query");
    const env = await setupBackground({
      activeRec: rec,
      openTabs: [{ id: 10, url: "https://top.test/" }],
    });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const stopGate = deferred<{ ok: boolean }>();
    env.sendMessageToTab.mockImplementation(() => stopGate.promise);

    const stopPromise = sendRuntime(env, { type: "TEACHONCE_STOP" });
    await vi.waitFor(() => expect(env.sendMessageToTab).toHaveBeenCalled());

    // Untargeted broadcast (no frameId arg) reaches unknown iframes after SW restart.
    expect(env.sendMessageToTab).toHaveBeenCalledWith(10, {
      type: "TEACHONCE_RECORDING_STOPPED",
      recordingId: "rec-stop-query",
    });

    const queryDuringStop = await sendRuntime(env, { type: "TEACHONCE_QUERY_RECORDING" });
    expect(queryDuringStop).toEqual({ active: false });

    stopGate.resolve({ ok: true });
    await stopPromise;
  });

  it("finding 7: stopping during start does not leave frames recording, and a late batch never restores recording state", async () => {
    const injectGate = deferred<unknown[]>();
    const env = await setupBackground({
      openTabs: [{ id: 7, url: "https://page.test/" }],
    });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    env.executeScript.mockImplementationOnce(() => injectGate.promise);

    const startPromise = sendRuntime(env, {
      type: "TEACHONCE_START",
      workflowName: "Race test",
    });
    await vi.waitFor(() => expect(env.executeScript).toHaveBeenCalled());

    // Call stop while start is still blocked inside injectIntoOpenTabs.
    const stopPromise = sendRuntime(env, { type: "TEACHONCE_STOP" });

    // Also queue a batch response right after stop is initiated.
    const batchPromise = sendRuntime(
      env,
      {
        type: "TEACHONCE_STREAM_BATCH",
        recordingId: env.activeRec?.id ?? "unknown",
        streamId: "s-late",
        seq: 0,
        events: [{ type: 3 }],
        interacted: true,
        topOrigin: "https://page.test",
        startedAt: Date.now(),
      },
      { tab: { id: 7, url: "https://page.test/" } as chrome.tabs.Tab, frameId: 0 },
    );

    injectGate.resolve([]);
    const [startRes, stopRes] = (await Promise.all([startPromise, stopPromise, batchPromise])) as [
      { ok: boolean; recordingId?: string },
      { ok: boolean; recordingId?: string },
      unknown,
    ];

    expect(startRes.ok).toBe(true);
    expect(stopRes.ok).toBe(true);
    expect(stopRes.recordingId).toBe(startRes.recordingId);
    expect(env.activeRec).toBeUndefined();

    // Stop broadcast must have been sent AFTER start broadcast.
    const calls = env.sendMessageToTab.mock.calls;
    const startIdx = calls.findIndex((c) => c[1]?.type === "TEACHONCE_RECORDING_STARTED");
    const stopIdx = calls.findIndex((c) => c[1]?.type === "TEACHONCE_RECORDING_STOPPED");
    expect(startIdx).toBeGreaterThanOrEqual(0);
    expect(stopIdx).toBeGreaterThan(startIdx);

    // Final mirrored state must be idle, never overwritten back to recording.
    await new Promise((r) => setTimeout(r, 20));
    expect((env.storage[STATE_STORAGE_KEY] as { status?: string })?.status).toBe("idle");
  });

  it("refuses TEACHONCE_CAPTURE and TEACHONCE_CAPTURE_SHOT on DASHBOARD_ORIGIN", async () => {
    const rec = makeActiveRec("rec-dash-cap");
    const env = await setupBackground({
      activeRec: rec,
      openTabs: [{ id: 1, url: `${DASHBOARD_ORIGIN}/library` }],
    });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const capRes = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: `${DASHBOARD_ORIGIN}/library` } as chrome.tabs.Tab },
    )) as { ok?: boolean; error?: string };
    expect(capRes.ok).toBe(false);
    expect(capRes.error).toContain("TeachOnce");

    const shotRes = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE_SHOT" },
      { tab: { id: 1, windowId: 1, url: `${DASHBOARD_ORIGIN}/library` } as chrome.tabs.Tab },
    )) as { dataUrl?: string | null; error?: string };
    expect(shotRes.dataUrl).toBeNull();
    expect(shotRes.error).toContain("TeachOnce");
  });
});
