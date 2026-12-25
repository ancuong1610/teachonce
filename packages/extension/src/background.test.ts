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
  addCapture: ReturnType<typeof vi.fn>;
  storageGet: ReturnType<typeof vi.fn>;
  storageSet: ReturnType<typeof vi.fn>;
  tabsQuery: ReturnType<typeof vi.fn>;
  tabsGet: ReturnType<typeof vi.fn>;
  captureVisibleTab: ReturnType<typeof vi.fn>;
  windowsGet: ReturnType<typeof vi.fn>;
  executeScript: ReturnType<typeof vi.fn>;
  sidePanelOpen: ReturnType<typeof vi.fn>;
  tabsCreate: ReturnType<typeof vi.fn>;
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
  const tabsQuery = vi.fn(async () => opts?.openTabs ?? [{ id: 1, windowId: 1, url: "https://app.test/", active: true }]);
  const tabsGet = vi.fn(async (id: number) => ({
    id,
    windowId: 1,
    url: "https://app.test/",
    active: true,
    width: 1280,
    height: 720,
  }));
  const captureVisibleTab = vi.fn(async () => "data:image/jpeg;base64,AAAA");
  const windowsGet = vi.fn(async (id: number) => ({ id, focused: true }));
  const executeScript = vi.fn(async () => [{ result: false }]);
  const sidePanelOpen = vi.fn(async () => undefined);
  const tabsCreate = vi.fn(async () => ({ id: 99 }));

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
      create: tabsCreate,
      get: tabsGet,
      captureVisibleTab,
    },
    windows: { get: windowsGet },
    scripting: { executeScript },
    sidePanel: {
      setPanelBehavior: vi.fn(async () => undefined),
      open: sidePanelOpen,
    },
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
  const addCapture = vi.fn(async () => undefined);

  vi.doMock("./recordingDb", () => ({
    MAX_RECORDING_DURATION_MS: 60 * 60 * 1000,
    addCapture,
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
    addCapture,
    storageGet,
    storageSet,
    tabsQuery,
    tabsGet,
    captureVisibleTab,
    windowsGet,
    executeScript,
    sidePanelOpen,
    tabsCreate,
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

  it("allows TEACHONCE_CAPTURE and TEACHONCE_CAPTURE_SHOT on DASHBOARD_ORIGIN", async () => {
    const rec = makeActiveRec("rec-dash-cap");
    const env = await setupBackground({
      activeRec: rec,
      openTabs: [{ id: 1, url: `${DASHBOARD_ORIGIN}/library` }],
    });
    env.tabsGet.mockResolvedValue({
      id: 1,
      windowId: 1,
      url: `${DASHBOARD_ORIGIN}/library`,
      active: true,
      width: 1280,
      height: 720,
    });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const capRes = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: `${DASHBOARD_ORIGIN}/library` } as chrome.tabs.Tab },
    )) as { ok?: boolean; captureId?: string };
    expect(capRes.ok).toBe(true);
    expect(capRes.captureId).toBeTruthy();

    const shotRes = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE_SHOT" },
      { tab: { id: 1, windowId: 1, url: `${DASHBOARD_ORIGIN}/library` } as chrome.tabs.Tab },
    )) as { dataUrl?: string | null };
    expect(shotRes.dataUrl).toBe("data:image/jpeg;base64,AAAA");
  });
});

describe("automatic screenshots and password guard", () => {
  it("skips manual capture when any frame has a visible password field", async () => {
    const rec = makeActiveRec("rec-pw-frame");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    // Frame 0 clean, frame 1 has a visible password field.
    env.executeScript.mockResolvedValueOnce([{ result: false }, { result: true }]);

    const capRes = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean; error?: string };
    expect(capRes.ok).toBe(false);
    expect(env.captureVisibleTab).not.toHaveBeenCalled();
    expect(env.addCapture).not.toHaveBeenCalled();
  });

  it("skips manual capture when the password-field check fails (fail closed)", async () => {
    const rec = makeActiveRec("rec-pw-err");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    env.executeScript.mockRejectedValueOnce(new Error("Cannot access frame"));

    const shotRes = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE_SHOT" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { dataUrl?: string | null };
    expect(shotRes.dataUrl).toBeNull();
    expect(env.captureVisibleTab).not.toHaveBeenCalled();
    expect(env.addCapture).not.toHaveBeenCalled();
  });

  it("hides #teachonce-overlay-host before manual capture and always restores it even on failure", async () => {
    const rec = makeActiveRec("rec-overlay-vis");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    env.captureVisibleTab.mockRejectedValueOnce(new Error("Capture failed"));

    const capRes = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean };
    expect(capRes.ok).toBe(false);

    const visCalls = env.executeScript.mock.calls.filter(
      (c) => Array.isArray(c[0]?.args) && c[0].args.length === 2,
    );
    expect(visCalls).toHaveLength(2);
    expect(visCalls[0][0].args).toEqual([false, "teachonce-review-layer"]);
    expect(visCalls[1][0].args).toEqual([true, "teachonce-review-layer"]);
  });

  it("takes an auto screenshot right after recording starts", async () => {
    const env = await setupBackground();
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const res = (await sendRuntime(env, {
      type: "TEACHONCE_START",
      workflowName: "Auto start",
    })) as { ok: boolean };
    expect(res.ok).toBe(true);

    await vi.waitFor(() => expect(env.addCapture).toHaveBeenCalledTimes(1));
  });

  it("takes an auto screenshot on New step", async () => {
    const rec = makeActiveRec("rec-phase-auto");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const res = (await sendRuntime(env, { type: "TEACHONCE_PHASE_CUT" })) as { ok: boolean };
    expect(res.ok).toBe(true);

    await vi.waitFor(() => expect(env.addCapture).toHaveBeenCalledTimes(1));
  });

  it("takes an auto screenshot just before Stop finalises", async () => {
    const rec = makeActiveRec("rec-stop-auto");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const res = (await sendRuntime(env, { type: "TEACHONCE_STOP" })) as { ok: boolean };
    expect(res.ok).toBe(true);
    expect(env.addCapture).toHaveBeenCalledTimes(1);
    expect(env.activeRec).toBeUndefined();
  });

  it("delays auto-capture hints by ~800ms, drops hints within 1200ms throttle, and skips after stop", async () => {
    vi.useFakeTimers();
    const rec = makeActiveRec("rec-hint");
    const env = await setupBackground({ activeRec: rec });
    await vi.advanceTimersByTimeAsync(10);

    // Send two rapid hints; the second must be dropped (not queued).
    await sendRuntime(
      env,
      { type: "TEACHONCE_AUTO_CAPTURE_HINT", trigger: "click" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );
    await sendRuntime(
      env,
      { type: "TEACHONCE_AUTO_CAPTURE_HINT", trigger: "enter" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );

    await vi.advanceTimersByTimeAsync(799);
    expect(env.addCapture).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(10);
    await Promise.resolve();
    expect(env.addCapture).toHaveBeenCalledTimes(1);

    // Another hint inside the 1200ms window must be dropped.
    await sendRuntime(
      env,
      { type: "TEACHONCE_AUTO_CAPTURE_HINT", trigger: "click" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );
    await vi.advanceTimersByTimeAsync(900);
    expect(env.addCapture).toHaveBeenCalledTimes(1);

    // After 1200ms, schedule one more hint, then stop before it fires — must NOT save.
    await vi.advanceTimersByTimeAsync(500);
    await sendRuntime(
      env,
      { type: "TEACHONCE_AUTO_CAPTURE_HINT", trigger: "click" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );
    await sendRuntime(env, { type: "TEACHONCE_STOP" });
    const countAtStop = env.addCapture.mock.calls.length;

    await vi.advanceTimersByTimeAsync(2000);
    expect(env.addCapture).toHaveBeenCalledTimes(countAtStop);
  });

  it("enforces max 40 auto screenshots per recording", async () => {
    vi.useFakeTimers();
    const rec = makeActiveRec("rec-cap-40");
    const env = await setupBackground({ activeRec: rec });
    await vi.advanceTimersByTimeAsync(10);

    for (let i = 0; i < 45; i += 1) {
      await sendRuntime(
        env,
        { type: "TEACHONCE_AUTO_CAPTURE_HINT", trigger: "click" },
        { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
      );
      await vi.advanceTimersByTimeAsync(2100);
    }

    expect(env.addCapture).toHaveBeenCalledTimes(40);
  });

  it("finding 1: stopRecording times out hung pre-stop screenshot at 1500ms and discards late save", async () => {
    vi.useFakeTimers();
    const rec = makeActiveRec("rec-stop-hang");
    const env = await setupBackground({ activeRec: rec });
    await vi.advanceTimersByTimeAsync(10);

    const captureGate = deferred<string>();
    env.captureVisibleTab.mockImplementationOnce(() => captureGate.promise);

    let stopDone = false;
    const stopPromise = sendRuntime(env, { type: "TEACHONCE_STOP" }).then((r) => {
      stopDone = true;
      return r;
    });

    await vi.advanceTimersByTimeAsync(1490);
    expect(stopDone).toBe(false);

    await vi.advanceTimersByTimeAsync(20);
    const res = (await stopPromise) as { ok: boolean };
    expect(res.ok).toBe(true);
    expect(env.activeRec).toBeUndefined();

    // Even if captureVisibleTab eventually resolves after timeout, nothing is saved.
    captureGate.resolve("data:image/jpeg;base64,LATE");
    await vi.advanceTimersByTimeAsync(50);
    expect(env.addCapture).not.toHaveBeenCalled();
  });

  it("finding 1: overlay hiding gives up waiting for a frame after 600ms", async () => {
    vi.useFakeTimers();
    const rec = makeActiveRec("rec-overlay-raf");
    const env = await setupBackground({ activeRec: rec });
    await vi.advanceTimersByTimeAsync(10);

    let capturedHideFn: ((vis: boolean) => Promise<void>) | undefined;
    env.executeScript.mockImplementation(async (opts: { args?: unknown[]; func: (vis: boolean) => Promise<void> }) => {
      if (Array.isArray(opts.args) && opts.args[0] === false) {
        capturedHideFn = opts.func;
      }
      return [{ result: { hasPassword: false, opaqueVisibleIframes: 0 } }];
    });

    await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );

    expect(capturedHideFn).toBeDefined();

    // Simulate a stuck rAF that never fires, and a minimal document stub.
    const prevDoc = (globalThis as { document?: unknown }).document;
    const prevRaf = (globalThis as { requestAnimationFrame?: unknown }).requestAnimationFrame;
    (globalThis as { document?: unknown }).document = { getElementById: () => null, querySelectorAll: () => [] };
    (globalThis as { requestAnimationFrame?: unknown }).requestAnimationFrame = () => 1;
    try {
      let resolved = false;
      const p = capturedHideFn!(false).then(() => {
        resolved = true;
      });
      await vi.advanceTimersByTimeAsync(599);
      expect(resolved).toBe(false);
      await vi.advanceTimersByTimeAsync(2);
      await p;
      expect(resolved).toBe(true);
    } finally {
      (globalThis as { document?: unknown }).document = prevDoc;
      (globalThis as { requestAnimationFrame?: unknown }).requestAnimationFrame = prevRaf;
    }
  });

  it("takes no screenshot when the toolbar cannot be hidden", async () => {
    const env = await setupBackground({ activeRec: makeActiveRec("rec-no-hide") });
    env.executeScript.mockImplementation(async (opts: { args?: unknown[] }) => {
      if (Array.isArray(opts.args) && opts.args[0] === false) throw new Error("cannot reach the page");
      return [{ result: { hasPassword: false, opaqueVisibleIframes: 0 } }];
    });

    const res = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok: boolean };

    expect(res.ok).toBe(false);
    expect(env.captureVisibleTab).not.toHaveBeenCalled();
  });

  it("stops even when a tab never answers while the recording starts", async () => {
    vi.useFakeTimers();
    const env = await setupBackground();
    await vi.advanceTimersByTimeAsync(10);
    /* A sleeping or frozen tab: the script call and the message never settle. */
    env.executeScript.mockImplementation(() => new Promise(() => undefined));
    env.sendMessageToTab.mockImplementation(() => new Promise(() => undefined));

    let started: { ok?: boolean } | undefined;
    let stopped: { ok?: boolean } | undefined;
    void sendRuntime(env, { type: "TEACHONCE_START", workflowName: "w" }).then((r) => (started = r as { ok: boolean }));
    await vi.advanceTimersByTimeAsync(100);
    void sendRuntime(env, { type: "TEACHONCE_STOP" }).then((r) => (stopped = r as { ok: boolean }));
    await vi.advanceTimersByTimeAsync(20_000);

    expect(started?.ok).toBe(true);
    expect(stopped?.ok).toBe(true);
  });

  it("a screenshot that hangs does not block the next one, and the toolbar comes back", async () => {
    vi.useFakeTimers();
    const env = await setupBackground({ activeRec: makeActiveRec("rec-shot-hang") });
    await vi.advanceTimersByTimeAsync(10);
    env.captureVisibleTab.mockImplementationOnce(() => new Promise(() => undefined));
    const from = { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab };

    const first = sendRuntime(env, { type: "TEACHONCE_CAPTURE" }, from);
    const second = sendRuntime(env, { type: "TEACHONCE_CAPTURE" }, from);
    await vi.advanceTimersByTimeAsync(6_000);

    expect((await first) as { ok: boolean }).toMatchObject({ ok: false });
    expect((await second) as { ok: boolean }).toMatchObject({ ok: true });
    const shown = env.executeScript.mock.calls.filter(
      (c) => (c as unknown as [{ args?: unknown[] }])[0].args?.[0] === true,
    );
    expect(shown.length).toBe(2);
  });

  it("a slow discard is never overtaken by the next Start", async () => {
    vi.useFakeTimers();
    const env = await setupBackground({ initialStorage: { "teachonce:saved-session-id": "old" } });
    await vi.advanceTimersByTimeAsync(10);
    const remove = (chrome.storage.local.remove as unknown as ReturnType<typeof vi.fn>);
    const plain = remove.getMockImplementation() as (keys: string | string[]) => Promise<void>;
    let slow = true;
    remove.mockImplementation(async (keys: string | string[]) => {
      if (slow && Array.isArray(keys) && keys.includes("teachonce:saved-session-id")) {
        slow = false;
        await new Promise((done) => setTimeout(done, 40_000));
      }
      return plain(keys);
    });

    const discarded = sendRuntime(env, { type: "TEACHONCE_DISCARD_RECORDING", sessionId: "old" });
    await vi.advanceTimersByTimeAsync(10);
    const started = sendRuntime(env, { type: "TEACHONCE_START", workflowName: "new" });
    await vi.advanceTimersByTimeAsync(60_000);
    await Promise.all([discarded, started]);

    expect((env.storage["teachonce:recorder-state"] as { status: string }).status).toBe("recording");
  });

  it("open tabs are told to record at once, even when injecting one never answers", async () => {
    vi.useFakeTimers();
    const env = await setupBackground();
    await vi.advanceTimersByTimeAsync(10);
    env.executeScript.mockImplementation((opts: { files?: string[] }) =>
      opts.files ? new Promise(() => undefined) : Promise.resolve([{ result: false }]),
    );

    void sendRuntime(env, { type: "TEACHONCE_START", workflowName: "w" });
    await vi.advanceTimersByTimeAsync(100);

    const told = env.sendMessageToTab.mock.calls.filter(
      (c) => (c as unknown as [number, { type: string }])[1].type === "TEACHONCE_RECORDING_STARTED",
    );
    expect(told.length).toBeGreaterThan(0);
  });

  it("finding 2: password check fails closed on missing frame result or empty results", async () => {
    const rec = makeActiveRec("rec-pw-missing");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    env.executeScript.mockResolvedValueOnce([{ result: { hasPassword: false, opaqueVisibleIframes: 0 } }, { result: undefined }]);
    const cap1 = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean };
    expect(cap1.ok).toBe(false);
    expect(env.captureVisibleTab).not.toHaveBeenCalled();

    env.executeScript.mockResolvedValueOnce([]);
    const cap2 = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean };
    expect(cap2.ok).toBe(false);
    expect(env.captureVisibleTab).not.toHaveBeenCalled();
  });

  it("finding 2: fails closed if a visible non-ad iframe returned no result, allows when frame answered", async () => {
    const rec = makeActiveRec("rec-pw-iframe");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    // Only 1 frame returned, yet top frame reported 1 unchecked visible cross-origin iframe.
    env.executeScript.mockResolvedValueOnce([{ result: { hasPassword: false, opaqueVisibleIframes: 1 } }]);
    const blocked = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean };
    expect(blocked.ok).toBe(false);
    expect(env.captureVisibleTab).not.toHaveBeenCalled();

    // Both frames returned clean results -> allowed.
    env.executeScript.mockResolvedValueOnce([
      { result: { hasPassword: false, opaqueVisibleIframes: 1 } },
      { result: { hasPassword: false, opaqueVisibleIframes: 0 } },
    ]);
    const allowed = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean };
    expect(allowed.ok).toBe(true);
    expect(env.captureVisibleTab).toHaveBeenCalledTimes(1);
  });

  it("finding 2: injected password check walks open shadow roots and ignores ad iframes", async () => {
    const rec = makeActiveRec("rec-pw-shadow");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    let pwCheckFn: (() => { hasPassword: boolean; opaqueVisibleIframes: number }) | undefined;
    env.executeScript.mockImplementationOnce(async (opts: { func: () => { hasPassword: boolean; opaqueVisibleIframes: number } }) => {
      pwCheckFn = opts.func;
      return [{ result: { hasPassword: false, opaqueVisibleIframes: 0 } }];
    });

    await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );
    expect(pwCheckFn).toBeDefined();

    // Minimal fake DOM with an open shadow root containing a visible password input and an ad iframe.
    class FakeHTMLElement {
      tagName: string;
      shadowRoot: FakeShadowRoot | null = null;
      attrs: Record<string, string>;
      rect: { width: number; height: number };
      constructor(tagName: string, attrs: Record<string, string> = {}, rect = { width: 200, height: 150 }) {
        this.tagName = tagName;
        this.attrs = attrs;
        this.rect = rect;
      }
      getAttribute(k: string) {
        return this.attrs[k] ?? null;
      }
      getBoundingClientRect() {
        return this.rect;
      }
    }
    class FakeIFrame extends FakeHTMLElement {
      get contentDocument() {
        throw new Error("cross-origin");
      }
    }
    class FakeShadowRoot {
      children: FakeHTMLElement[];
      constructor(children: FakeHTMLElement[]) {
        this.children = children;
      }
      querySelectorAll(sel: string) {
        if (sel === "*") return this.children;
        return this.children.filter((c) => c.tagName === "INPUT" && c.attrs.type === "password");
      }
    }

    const prevDoc = (globalThis as { document?: unknown }).document;
    const prevWin = (globalThis as { window?: unknown }).window;
    const prevHTMLElement = (globalThis as { HTMLElement?: unknown }).HTMLElement;
    const prevHTMLIFrameElement = (globalThis as { HTMLIFrameElement?: unknown }).HTMLIFrameElement;

    const hostWithPw = new FakeHTMLElement("DIV");
    hostWithPw.shadowRoot = new FakeShadowRoot([new FakeHTMLElement("INPUT", { type: "password" }, { width: 120, height: 24 })]);
    const adIframe = new FakeIFrame("IFRAME", { src: "https://securepubads.g.doubleclick.net/gampad/ads" }, { width: 300, height: 250 });

    (globalThis as { HTMLElement?: unknown }).HTMLElement = FakeHTMLElement;
    (globalThis as { HTMLIFrameElement?: unknown }).HTMLIFrameElement = FakeIFrame;
    (globalThis as { window?: unknown }).window = {
      getComputedStyle: () => ({ display: "block", visibility: "visible", opacity: "1" }),
    };

    try {
      (globalThis as { document?: unknown }).document = {
        querySelectorAll: (sel: string) => (sel === "*" ? [hostWithPw, adIframe] : []),
      };
      expect(pwCheckFn!()).toEqual({ hasPassword: true, opaqueVisibleIframes: 0 });

      // Remove password input: ad iframe should NOT increment opaqueVisibleIframes.
      hostWithPw.shadowRoot = new FakeShadowRoot([]);
      expect(pwCheckFn!()).toEqual({ hasPassword: false, opaqueVisibleIframes: 0 });

      // Non-ad visible cross-origin iframe SHOULD increment opaqueVisibleIframes.
      const loginIframe = new FakeIFrame("IFRAME", { src: "https://auth.example.com/login" }, { width: 400, height: 300 });
      (globalThis as { document?: unknown }).document = {
        querySelectorAll: (sel: string) => (sel === "*" ? [adIframe, loginIframe] : []),
      };
      expect(pwCheckFn!()).toEqual({ hasPassword: false, opaqueVisibleIframes: 1 });
    } finally {
      (globalThis as { document?: unknown }).document = prevDoc;
      (globalThis as { window?: unknown }).window = prevWin;
      (globalThis as { HTMLElement?: unknown }).HTMLElement = prevHTMLElement;
      (globalThis as { HTMLIFrameElement?: unknown }).HTMLIFrameElement = prevHTMLIFrameElement;
    }
  });

  it("finding 3: captureVisibleForTab requires windowId match and discards if tab deactivates during capture", async () => {
    const rec = makeActiveRec("rec-win-check");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    // windowId mismatch before capture.
    env.tabsGet.mockResolvedValueOnce({
      id: 1,
      windowId: 99,
      url: "https://app.test/",
      active: true,
      width: 1280,
      height: 720,
    });
    const mismatch = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean };
    expect(mismatch.ok).toBe(false);
    expect(env.captureVisibleTab).not.toHaveBeenCalled();

    // Tab becomes inactive while captureVisibleTab is running -> image discarded.
    env.tabsGet
      .mockResolvedValueOnce({
        id: 1,
        windowId: 1,
        url: "https://app.test/",
        active: true,
        width: 1280,
        height: 720,
      })
      .mockResolvedValueOnce({
        id: 1,
        windowId: 1,
        url: "https://app.test/",
        active: false,
        width: 1280,
        height: 720,
      });
    const switched = (await sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok?: boolean };
    expect(switched.ok).toBe(false);
    expect(env.captureVisibleTab).toHaveBeenCalledTimes(1);
    expect(env.addCapture).not.toHaveBeenCalled();
  });

  it("finding 4: capture mutex serializes concurrent manual and auto shots so visibility restore never races", async () => {
    const rec = makeActiveRec("rec-mutex");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const visOrder: boolean[] = [];
    env.executeScript.mockImplementation(async (opts: { args?: unknown[] }) => {
      if (Array.isArray(opts.args) && opts.args.length === 2) {
        visOrder.push(Boolean(opts.args[0]));
      }
      return [{ result: { hasPassword: false, opaqueVisibleIframes: 0 } }];
    });

    const firstCapGate = deferred<string>();
    env.captureVisibleTab
      .mockImplementationOnce(() => firstCapGate.promise)
      .mockResolvedValueOnce("data:image/jpeg;base64,BBBB");

    // Start two manual captures concurrently (one via TEACHONCE_CAPTURE, one via TEACHONCE_CAPTURE_SHOT).
    const p1 = sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );
    const p2 = sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE_SHOT" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );

    await vi.waitFor(() => expect(visOrder).toEqual([false]));
    firstCapGate.resolve("data:image/jpeg;base64,AAAA");
    await Promise.all([p1, p2]);

    // Strictly serialized: hide, show, hide, show.
    expect(visOrder).toEqual([false, true, false, true]);
  });

  it("finding 5: manual shot does not save if recording stopped/discarded during capture", async () => {
    const rec = makeActiveRec("rec-discard-race");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const capGate = deferred<string>();
    env.captureVisibleTab.mockImplementationOnce(() => capGate.promise);

    const shotPromise = sendRuntime(
      env,
      { type: "TEACHONCE_CAPTURE" },
      { tab: { id: 1, windowId: 1, url: "https://app.test/" } as chrome.tabs.Tab },
    );

    await vi.waitFor(() => expect(env.captureVisibleTab).toHaveBeenCalledTimes(1));

    // Recording is no longer active when capture returns (e.g. stopped or switched).
    env.getActiveRecording.mockResolvedValueOnce(undefined);
    capGate.resolve("data:image/jpeg;base64,STALE");

    const res = (await shotPromise) as { ok?: boolean };
    expect(res.ok).toBe(false);
    expect(env.addCapture).not.toHaveBeenCalled();
  });

  it("finding 6: discardRecording cleans up persisted removed-captures and review-draft keys", async () => {
    const env = await setupBackground({
      initialStorage: {
        "teachonce:saved-session-id": "rec-disc",
        "teachonce:removed-captures:rec-disc": ["c1", "c2"],
        "teachonce:review-draft:rec-disc": {
          workflowName: "Draft name",
          redactions: { c1: [{ id: "r1", x: 0.1, y: 0.1, w: 0.2, h: 0.2 }] },
          removedLabels: ["Secret"],
        },
      },
    });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    const res = (await sendRuntime(env, {
      type: "TEACHONCE_DISCARD_RECORDING",
      sessionId: "rec-disc",
    })) as { ok: boolean };
    expect(res.ok).toBe(true);
    expect(env.storage["teachonce:removed-captures:rec-disc"]).toBeUndefined();
    expect(env.storage["teachonce:review-draft:rec-disc"]).toBeUndefined();
  });

  it("TEACHONCE_STOP calls chrome.sidePanel.open synchronously before awaits and never opens a tab", async () => {
    const gate = deferred<void>();
    const rec = makeActiveRec("rec-stop-panel");
    const env = await setupBackground({ activeRec: rec, blockStartupGet: gate.promise });

    const callPromise = sendRuntime(
      env,
      { type: "TEACHONCE_STOP" },
      { tab: { id: 7, windowId: 42, url: "https://app.test/" } as chrome.tabs.Tab },
    );

    // Must be called synchronously even while startupReady is still blocked.
    expect(env.sidePanelOpen).toHaveBeenCalledTimes(1);
    expect(env.sidePanelOpen).toHaveBeenCalledWith({ windowId: 42 });

    gate.resolve();
    const res = (await callPromise) as { ok: boolean; recordingId?: string };
    expect(res.ok).toBe(true);
    expect(res.recordingId).toBe("rec-stop-panel");
    expect(env.tabsCreate).not.toHaveBeenCalled();
  });

  it("TEACHONCE_STOP catches sidePanel.open errors and still finishes stopping", async () => {
    const rec = makeActiveRec("rec-stop-open-err");
    const env = await setupBackground({ activeRec: rec });
    await vi.waitFor(() => expect(env.storageSet).toHaveBeenCalled());

    env.sidePanelOpen.mockRejectedValueOnce(new Error("no user gesture"));

    const res = (await sendRuntime(
      env,
      { type: "TEACHONCE_STOP" },
      { tab: { id: 1, windowId: 5, url: "https://app.test/" } as chrome.tabs.Tab },
    )) as { ok: boolean };
    expect(res.ok).toBe(true);
    expect(env.tabsCreate).not.toHaveBeenCalled();
  });
});
