import type {
  ExtensionMessage,
  RecordedSession,
  RecorderState,
} from "@teachonce/shared";

import {
  BACKEND_URL,
  CLEANED_SESSION_STORAGE_KEY,
  DASHBOARD_URL,
  ENABLED_STORAGE_KEY,
  NOTICE_STORAGE_KEY,
  RECORDING_TAB_SESSION_KEY,
  SEND_STATE_STORAGE_KEY,
  SESSION_STORAGE_KEY,
  STATE_STORAGE_KEY,
} from "./config";
import { IDLE_SEND_STATE, runSendFlow, type SendState } from "./sendFlow";
import {
  buildPhasesFromSession,
  clearSessionsAfterUploadInStorage,
  discardSessionFromStorage,
  normalizeStaleSendingState,
  rebuildStateFromStorage,
  saveNewSessionToStorage,
} from "./sessionStorage";
import { errorMessage, uploadRecording } from "./upload";

/** Tab currently being recorded, if any (mirrored in chrome.storage.session). */
let recordingTabId: number | null = null;
let recordingTabIdLoaded = false;
let recordingTabIdLoadPromise: Promise<number | null> | null = null;
/** Last known recorder status, derived from storage after a service worker restart. */
let lastRecorderStatus: RecorderState["status"] | null = null;
let statusInitPromise: Promise<RecorderState["status"]> | null = null;
/** Monotonic counter incremented when a recording starts, stops, or resets. */
let recordingEpoch = 0;
/** Monotonic counter incremented on each navigation/load event for the recording tab. */
let navCheckSeq = 0;
/** Count of active startRecording calls, so an in-flight start cannot be reset by onUpdated. */
let startsInFlight = 0;
/** Guard against overlapping send flows. */
let sendInFlight: Promise<SendState> | null = null;

async function getLastRecorderStatus(): Promise<RecorderState["status"]> {
  if (lastRecorderStatus !== null) return lastRecorderStatus;
  if (!statusInitPromise) {
    statusInitPromise = chrome.storage.local
      .get(STATE_STORAGE_KEY)
      .then((store): RecorderState["status"] => {
        const stored = store[STATE_STORAGE_KEY] as RecorderState | undefined;
        // Only populate from storage if nothing updated it while we were awaiting.
        if (lastRecorderStatus === null) {
          lastRecorderStatus = stored?.status ?? "idle";
        }
        return lastRecorderStatus;
      })
      .catch((): RecorderState["status"] => "idle")
      .finally(() => {
        statusInitPromise = null;
      });
  }
  return statusInitPromise;
}

function getRecordingTabId(): Promise<number | null> {
  if (recordingTabIdLoaded) return Promise.resolve(recordingTabId);
  if (!recordingTabIdLoadPromise) {
    recordingTabIdLoadPromise = chrome.storage.session
      .get(RECORDING_TAB_SESSION_KEY)
      .then((store): number | null => {
        // Only populate from storage if setRecordingTabId did not run while reading.
        if (!recordingTabIdLoaded) {
          const id = store[RECORDING_TAB_SESSION_KEY];
          recordingTabId = typeof id === "number" ? id : null;
          recordingTabIdLoaded = true;
        }
        return recordingTabId;
      })
      .catch((): number | null => recordingTabId)
      .finally(() => {
        recordingTabIdLoadPromise = null;
      });
  }
  return recordingTabIdLoadPromise;
}

async function setRecordingTabId(tabId: number | null): Promise<void> {
  recordingTabId = tabId;
  recordingTabIdLoaded = true;
  try {
    if (tabId === null) {
      await chrome.storage.session.remove(RECORDING_TAB_SESSION_KEY);
    } else {
      await chrome.storage.session.set({ [RECORDING_TAB_SESSION_KEY]: tabId });
    }
  } catch {
    /* ignore session storage errors */
  }
}

void getRecordingTabId();
void getLastRecorderStatus();

const OFFSCREEN_PATH = "src/offscreen/index.html";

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

/**
 * On service worker startup, any leftover "sending" state can never finish,
 * so turn it into "failed" with retry.
 */
async function recoverStaleSending(): Promise<void> {
  try {
    const store = await chrome.storage.local.get(SEND_STATE_STORAGE_KEY);
    const current = store[SEND_STATE_STORAGE_KEY] as SendState | undefined;
    const recovered = normalizeStaleSendingState(current, { force: true });
    if (recovered) {
      await chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: recovered });
    }
  } catch {
    /* ignore startup read errors */
  }
}
void recoverStaleSending();

async function resetRecordingForTabEvent(baseReason: string): Promise<void> {
  recordingEpoch += 1;
  navCheckSeq += 1;
  await setRecordingTabId(null);
  lastRecorderStatus = "idle";
  await rebuildStateFromStorage(chrome.storage.local, IDLE_STATE, {
    notice: (hasSession) =>
      hasSession
        ? `${baseReason} This is your earlier recording.`
        : `${baseReason} Start a new recording when ready.`,
  });
}

async function verifyRecorderAliveAfterLoad(tabId: number): Promise<void> {
  if (startsInFlight > 0) return;
  const myCheckSeq = ++navCheckSeq;
  const myEpoch = recordingEpoch;

  const stillValid = async (): Promise<boolean> => {
    if (myCheckSeq !== navCheckSeq) return false;
    if (myEpoch !== recordingEpoch) return false;
    if (startsInFlight > 0) return false;
    const activeTabId = await getRecordingTabId();
    if (activeTabId !== tabId) return false;
    try {
      const tab = await chrome.tabs.get(tabId);
      if (tab.status !== "complete") return false;
    } catch {
      // Tab closed; onRemoved handles cleanup.
      return false;
    }
    return true;
  };

  if (!(await stillValid())) return;

  let live = false;
  try {
    const res = (await chrome.tabs.sendMessage(tabId, {
      type: "TEACHONCE_PING_RECORDER",
    } satisfies ExtensionMessage)) as { live?: boolean } | undefined;
    live = res?.live === true;
  } catch {
    // No content script responded on a tab that has finished loading.
    live = false;
  }

  if (live) return;
  if (!(await stillValid())) return;

  await resetRecordingForTabEvent(
    "The recorded page reloaded or changed, so recording stopped.",
  );
}

chrome.tabs.onRemoved.addListener((tabId) => {
  void getRecordingTabId().then((activeTabId) => {
    if (activeTabId !== null && tabId === activeTabId) {
      void resetRecordingForTabEvent(
        "The recorded tab was closed, so recording stopped.",
      );
    }
  });
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  // Never stop a recording on an address change alone (hash / pushState).
  if (changeInfo.status !== "loading" && changeInfo.status !== "complete") return;
  void getRecordingTabId().then((activeTabId) => {
    if (activeTabId === null || tabId !== activeTabId) return;
    if (changeInfo.status === "loading") {
      // Invalidate any in-flight liveness check from an earlier load.
      navCheckSeq += 1;
      return;
    }
    void verifyRecorderAliveAfterLoad(tabId);
  });
});

chrome.runtime.onInstalled.addListener(() => {
  void chrome.storage.local.set({ [STATE_STORAGE_KEY]: IDLE_STATE });
  // The overlay is opt-out, not opt-in: default it on without clobbering a
  // choice the user already made.
  void chrome.storage.local.get(ENABLED_STORAGE_KEY).then((v) => {
    if (v[ENABLED_STORAGE_KEY] === undefined)
      void chrome.storage.local.set({ [ENABLED_STORAGE_KEY]: true });
  });
  // Clicking the toolbar icon opens the side panel (there is no popup).
  void chrome.sidePanel
    ?.setPanelBehavior?.({ openPanelOnActionClick: true })
    .catch(() => undefined);
  // Also fires when an unpacked extension is reloaded.
  void injectIntoOpenTabs();
});

/**
 * Chrome only runs content scripts on pages loaded after install. Tabs already
 * open when the extension is installed, updated or reloaded get no toolbar —
 * or keep a dead one from the old version — until they are reloaded, which is
 * exactly where a person first tries it. Put a live one in every open page.
 */
async function injectIntoOpenTabs(): Promise<void> {
  const files = chrome.runtime.getManifest().content_scripts?.[0]?.js ?? [];
  if (!files.length) return;
  const tabs = await chrome.tabs
    .query({ url: ["http://*/*", "https://*/*"] })
    .catch(() => [] as chrome.tabs.Tab[]);
  await Promise.all(
    tabs.map((t) =>
      t.id == null
        ? undefined
        : chrome.scripting
            .executeScript({ target: { tabId: t.id }, files })
            .catch(() => undefined), // pages Chrome protects, e.g. the Web Store
    ),
  );
}

chrome.runtime.onMessage.addListener((raw, sender, sendResponse) => {
  const msg = raw as ExtensionMessage;

  switch (msg.type) {
    case "TEACHONCE_START": {
      startRecording(msg.workflowName).then(sendResponse, (e: unknown) =>
        sendResponse({ ok: false, error: errorMessage(e) }),
      );
      return true; // async response
    }

    case "TEACHONCE_RENAME_PHASE": {
      void Promise.all([getRecordingTabId(), getLastRecorderStatus()]).then(
        ([activeTabId, status]) => {
          if (activeTabId !== null && status !== "idle") {
            forwardToRecordingTab(msg).then(sendResponse, () =>
              sendResponse({ ok: false }),
            );
          } else {
            renameStoredPhase(msg.id, msg.title).then(sendResponse, (e: unknown) =>
              sendResponse({ ok: false, error: errorMessage(e) }),
            );
          }
        },
      );
      return true;
    }

    case "TEACHONCE_STOP":
    case "TEACHONCE_PHASE_CUT":
    case "TEACHONCE_CAPTURE":
    case "TEACHONCE_RERECORD":
    case "TEACHONCE_CANCEL_RERECORD": {
      forwardToRecordingTab(msg).then(sendResponse, () => sendResponse({ ok: false }));
      return true;
    }

    case "TEACHONCE_DISCARD_RECORDING": {
      discardRecording(msg.sessionId).then(sendResponse, (e: unknown) =>
        sendResponse({ ok: false, error: errorMessage(e) }),
      );
      return true;
    }

    case "TEACHONCE_DOWNLOAD_UNSAVED": {
      const filename =
        typeof msg.filename === "string" && msg.filename.length > 0
          ? msg.filename
          : `teachonce-unsaved-NOT-REDACTED-${msg.session.id}.json`;
      downloadSessionViaOffscreen(msg.session, filename).then(
        () => sendResponse({ ok: true, filename }),
        (e: unknown) => sendResponse({ ok: false, error: errorMessage(e) }),
      );
      return true;
    }

    case "TEACHONCE_UPLOAD_SESSION": {
      startSendFlow(msg.sessionId).then(sendResponse, (e: unknown) =>
        sendResponse({
          phase: "failed",
          sessionId: msg.sessionId,
          error: errorMessage(e),
        } satisfies SendState),
      );
      return true; // async response
    }

    case "TEACHONCE_QUERY_STATE": {
      void chrome.storage.local
        .get(STATE_STORAGE_KEY)
        .then((v) => sendResponse(v[STATE_STORAGE_KEY] ?? IDLE_STATE));
      return true;
    }

    case "TEACHONCE_STATE": {
      // From the content script — mirror into storage for the side panel.
      // Never duplicate screenshot thumbnails in STATE_STORAGE_KEY; the side
      // panel reads thumbnails straight from SESSION_STORAGE_KEY.
      const nextState = msg.state;
      const senderTabId = sender.tab?.id;
      const applyState = (prevStatus: RecorderState["status"]) => {
        lastRecorderStatus = nextState.status;
        const slimState: RecorderState = {
          ...nextState,
          phases: nextState.phases.map((p) => ({ ...p, thumbs: [] })),
        };
        const updates: Record<string, unknown> = {
          [STATE_STORAGE_KEY]: slimState,
        };
        // Clear previous send outcome and tab notice when a new recording starts.
        if (prevStatus === "idle" && nextState.status !== "idle") {
          recordingEpoch += 1;
          updates[SEND_STATE_STORAGE_KEY] = IDLE_SEND_STATE;
          void chrome.storage.local.remove(NOTICE_STORAGE_KEY);
        }
        void chrome.storage.local.set(updates);
        if (nextState.status !== "idle") {
          void setRecordingTabId(senderTabId ?? recordingTabId);
        }
      };
      if (lastRecorderStatus !== null) {
        applyState(lastRecorderStatus);
      } else {
        const stateEpoch = recordingEpoch;
        void getLastRecorderStatus().then((prevStatus) => {
          if (stateEpoch !== recordingEpoch) return;
          applyState(prevStatus);
        });
      }
      return false;
    }

    case "TEACHONCE_SESSION": {
      recordingEpoch += 1;
      navCheckSeq += 1;
      void setRecordingTabId(null);
      lastRecorderStatus = "idle";
      const s = msg.session;
      const phases = buildPhasesFromSession(s);
      saveNewSession(s, phases).then(
        () => sendResponse({ ok: true }),
        async (e: unknown) => {
          await rebuildStateFromStorage(chrome.storage.local, IDLE_STATE, {
            notice: (hasSession) =>
              hasSession
                ? "Your new recording could not be saved. This is your earlier recording."
                : "Your new recording could not be saved.",
          }).catch(() => undefined);
          sendResponse({ ok: false, error: errorMessage(e) });
        },
      );
      return true; // async response — content script always gets an answer
    }

    default:
      return false;
  }
});

/**
 * The content script asks the background to grab a screenshot it cannot take
 * itself.
 *
 * `captureVisibleTab` photographs whichever tab is *visible* in the window — not
 * the tab that asked. If the recorded tab has been backgrounded (the user
 * switched tabs, or another window took focus) the shot would silently be of
 * someone else's page, so refuse instead of capturing the wrong thing.
 */
chrome.runtime.onMessage.addListener((raw, sender, sendResponse) => {
  if ((raw as { type?: string })?.type !== "TEACHONCE_CAPTURE_SHOT") return false;
  const tabId = sender.tab?.id;
  const windowId = sender.tab?.windowId;
  if (tabId == null || windowId == null) {
    sendResponse({ dataUrl: null, error: "No tab to capture." });
    return true;
  }
  chrome.tabs
    .get(tabId)
    .then((tab) => {
      if (!tab.active)
        throw new Error(
          "The recorded tab is not in front — bring it back to capture this step.",
        );
      return chrome.windows.get(windowId).then((win) => {
        if (win.focused === false)
          throw new Error(
            "The recorded window is not focused — click it and capture again.",
          );
        return chrome.tabs.captureVisibleTab(windowId, { format: "jpeg", quality: 55 });
      });
    })
    .then((dataUrl) => sendResponse({ dataUrl }))
    .catch((e: Error) => sendResponse({ dataUrl: null, error: e.message }));
  return true;
});

/* ------------------------------------------------------------------ */

const RECORDABLE = /^https?:/i;

/**
 * The web page tab to record.
 *
 * A service worker has no "current window", so `currentWindow: true` can
 * legitimately return nothing — try `lastFocusedWindow` first. And the active
 * tab is not always recordable (a chrome:// page, or the side panel rendered as
 * a tab in tests), so fall back to the most recently used http(s) tab.
 */
async function findActiveTab(): Promise<chrome.tabs.Tab | undefined> {
  const recordable = (tabs: chrome.tabs.Tab[]) =>
    tabs.filter((t) => t.id != null && t.url && RECORDABLE.test(t.url));

  const mostRecent = (tabs: chrome.tabs.Tab[]) =>
    recordable(tabs).sort(
      (a, b) =>
        ((b as { lastAccessed?: number }).lastAccessed ?? 0) -
        ((a as { lastAccessed?: number }).lastAccessed ?? 0),
    )[0];

  const attempts: Array<() => Promise<chrome.tabs.Tab | undefined>> = [
    async () => recordable(await chrome.tabs.query({ active: true, lastFocusedWindow: true }))[0],
    async () => recordable(await chrome.tabs.query({ active: true, currentWindow: true }))[0],
    async () => mostRecent(await chrome.tabs.query({ lastFocusedWindow: true })),
    async () => mostRecent(await chrome.tabs.query({})),
  ];

  for (const attempt of attempts) {
    const tab = await attempt().catch(() => undefined);
    if (tab) return tab;
  }
  return undefined;
}

/**
 * Content scripts are only injected when a page loads. A tab that was already
 * open when the extension was installed or reloaded has none, so inject the
 * declared content script on demand before giving up.
 */
async function ensureContentScript(tabId: number): Promise<void> {
  const files = chrome.runtime.getManifest().content_scripts?.[0]?.js ?? [];
  if (!files.length) throw new Error("No content script declared in the manifest.");
  await chrome.scripting.executeScript({ target: { tabId }, files });
}

/**
 * The injected script loads a module, reads storage and mounts React before it
 * listens, so the first message can arrive too early. A fixed 350ms wait lost
 * that race on heavier pages; retry for up to ~3s instead.
 */
async function sendWhenReady(tabId: number, msg: ExtensionMessage): Promise<void> {
  let last: unknown;
  for (let i = 0; i < 12; i++) {
    try {
      await chrome.tabs.sendMessage(tabId, msg);
      return;
    } catch (e) {
      last = e;
      await new Promise((r) => setTimeout(r, 250));
    }
  }
  throw last;
}

async function startRecording(
  workflowName?: string,
): Promise<{ ok: boolean; error?: string }> {
  const tab = await findActiveTab();
  if (!tab?.id) {
    return {
      ok: false,
      error:
        "Open a normal http(s) page in the active tab first — Chrome pages and the Web Store can't be recorded.",
    };
  }

  startsInFlight += 1;
  recordingEpoch += 1;
  navCheckSeq += 1;
  await setRecordingTabId(tab.id);
  const msg = { type: "TEACHONCE_START", workflowName } satisfies ExtensionMessage;

  try {
    try {
      await chrome.tabs.sendMessage(tab.id, msg);
      await chrome.storage.local.remove(NOTICE_STORAGE_KEY);
      await chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE });
      return { ok: true };
    } catch {
      // Not injected yet — inject, then retry once.
    }

    try {
      await ensureContentScript(tab.id);
      await sendWhenReady(tab.id, msg);
      await chrome.storage.local.remove(NOTICE_STORAGE_KEY);
      await chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE });
      return { ok: true };
    } catch (e) {
      await setRecordingTabId(null);
      await rebuildStateFromStorage(chrome.storage.local, IDLE_STATE);
      return {
        ok: false,
        error: `Could not attach to “${tab.title ?? tab.url}”. Reload that tab and try again. (${
          e instanceof Error ? e.message : String(e)
        })`,
      };
    }
  } finally {
    startsInFlight -= 1;
  }
}

async function forwardToRecordingTab(
  msg: ExtensionMessage,
): Promise<{ ok: boolean; error?: string }> {
  const activeTabId = await getRecordingTabId();
  const tabId = activeTabId ?? (await findActiveTab())?.id;
  if (tabId == null) {
    if (msg.type === "TEACHONCE_STOP") {
      await resetRecordingForTabEvent(
        "No live recorder was found to stop.",
      );
    }
    return { ok: false, error: "No tab is being recorded." };
  }
  try {
    const res = (await chrome.tabs.sendMessage(tabId, msg)) as
      | { live?: boolean }
      | undefined;
    if (msg.type === "TEACHONCE_STOP" && res?.live !== true) {
      await resetRecordingForTabEvent(
        "No recording was running in this tab.",
      );
      return { ok: false, error: "No recording was running in this tab." };
    }
    return { ok: true };
  } catch (e) {
    if (msg.type === "TEACHONCE_STOP") {
      await resetRecordingForTabEvent(
        "Could not reach the recorder to stop.",
      );
    }
    return { ok: false, error: errorMessage(e) };
  }
}

/* ------------------------------------------------------------------ */

async function saveNewSession(
  session: RecordedSession,
  phases: RecorderState["phases"],
): Promise<void> {
  await saveNewSessionToStorage(
    chrome.storage.local,
    session,
    phases,
    IDLE_STATE,
  );
  await chrome.storage.local.remove(NOTICE_STORAGE_KEY);
}

async function renameStoredPhase(
  phaseId: string,
  title: string,
): Promise<{ ok: boolean; error?: string }> {
  const trimmed = title.trim();
  if (!trimmed) return { ok: false, error: "Phase title cannot be empty." };
  const store = await chrome.storage.local.get([
    SESSION_STORAGE_KEY,
    STATE_STORAGE_KEY,
  ]);
  const session = store[SESSION_STORAGE_KEY] as RecordedSession | undefined;
  const state = (store[STATE_STORAGE_KEY] as RecorderState | undefined) ?? IDLE_STATE;

  if (!session) {
    return { ok: false, error: "No saved recording to rename." };
  }

  const nextPhases = session.phases.map((p) =>
    p.id === phaseId ? { ...p, title: trimmed } : p,
  );
  const nextSession: RecordedSession = { ...session, phases: nextPhases };
  const nextState: RecorderState = {
    ...state,
    phases: state.phases.map((p) =>
      p.id === phaseId ? { ...p, title: trimmed } : p,
    ),
  };

  await chrome.storage.local.set({
    [SESSION_STORAGE_KEY]: nextSession,
    [STATE_STORAGE_KEY]: nextState,
  });
  return { ok: true };
}

async function discardRecording(
  sessionId: string,
): Promise<{ ok: boolean; error?: string }> {
  const [activeTabId, status] = await Promise.all([
    getRecordingTabId(),
    getLastRecorderStatus(),
  ]);
  if (activeTabId !== null || status !== "idle") {
    return {
      ok: false,
      error: "Stop the current recording before discarding.",
    };
  }
  const result = await discardSessionFromStorage(
    chrome.storage.local,
    sessionId,
    IDLE_STATE,
  );
  if (!result.deleted) {
    return {
      ok: false,
      error:
        result.reason === "running"
          ? "Stop the current recording before discarding."
          : "No matching recording found to discard.",
    };
  }
  return { ok: true };
}

function startSendFlow(expectedSessionId: string): Promise<SendState> {
  if (sendInFlight) return sendInFlight;
  const p = runSendFlow({
    expectedSessionId,
    getCleanedSession: async () => {
      const store = await chrome.storage.local.get(CLEANED_SESSION_STORAGE_KEY);
      return store[CLEANED_SESSION_STORAGE_KEY] as RecordedSession | undefined;
    },
    clearSessionsAfterUpload: async (uploadedSessionId) => {
      await clearSessionsAfterUploadInStorage(
        chrome.storage.local,
        uploadedSessionId,
        IDLE_STATE,
      );
    },
    saveState: async (state) => {
      await chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: state });
    },
    upload: (session) =>
      uploadRecording({
        backendUrl: BACKEND_URL,
        session,
        fetchFn: fetch,
      }),
    openTab: async (url) => {
      await chrome.tabs.create({ url });
    },
    dashboardUrl: DASHBOARD_URL,
  }).finally(() => {
    sendInFlight = null;
  });
  sendInFlight = p;
  return p;
}

// Allow the extension review page to download the cleaned recording via offscreen Blob URL.
chrome.runtime.onMessage.addListener((raw, _sender, sendResponse) => {
  const msg = raw as { type?: string; filename?: string } | undefined;
  if (msg?.type !== "TEACHONCE_DOWNLOAD_CLEANED") return false;
  chrome.storage.local
    .get(CLEANED_SESSION_STORAGE_KEY)
    .then(async (store) => {
      const cleaned = store[CLEANED_SESSION_STORAGE_KEY] as RecordedSession | undefined;
      if (!cleaned) {
        throw new Error("No cleaned recording found in storage.");
      }
      const filename =
        typeof msg.filename === "string" && msg.filename.length > 0
          ? msg.filename
          : `teachonce-recording-${cleaned.id}.json`;
      await downloadSessionViaOffscreen(cleaned, filename);
      sendResponse({ ok: true, filename });
    })
    .catch((e: unknown) => {
      sendResponse({ ok: false, error: errorMessage(e) });
    });
  return true;
});

async function ensureOffscreenDocument(): Promise<void> {
  const offscreenUrl = chrome.runtime.getURL(OFFSCREEN_PATH);
  if (typeof chrome.runtime.getContexts === "function") {
    const existing = await chrome.runtime.getContexts({
      contextTypes: [chrome.runtime.ContextType.OFFSCREEN_DOCUMENT],
      documentUrls: [offscreenUrl],
    });
    if (existing.length > 0) return;
  }
  await chrome.offscreen.createDocument({
    url: OFFSCREEN_PATH,
    reasons: [chrome.offscreen.Reason.BLOBS],
    justification:
      "Create a Blob URL to download recorded sessions larger than Chrome's 2 MB data URL limit.",
  });
}

function waitForDownload(downloadId: number): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    let settled = false;
    const finish = (err?: Error) => {
      if (settled) return;
      settled = true;
      chrome.downloads.onChanged.removeListener(onChanged);
      if (err) reject(err);
      else resolve();
    };

    const onChanged = (delta: chrome.downloads.DownloadDelta) => {
      if (delta.id !== downloadId) return;
      const nextState = delta.state?.current;
      if (nextState === "complete") {
        finish();
      } else if (nextState === "interrupted") {
        finish(
          new Error(
            delta.error?.current
              ? `Download interrupted: ${delta.error.current}`
              : "Download was interrupted.",
          ),
        );
      }
    };

    chrome.downloads.onChanged.addListener(onChanged);

    // Handle the rare case where the download finished before the listener attached.
    void chrome.downloads.search({ id: downloadId }).then(
      (items) => {
        const item = items[0];
        if (!item) return;
        if (item.state === "complete") {
          finish();
        } else if (item.state === "interrupted") {
          finish(
            new Error(
              item.error
                ? `Download interrupted: ${item.error}`
                : "Download was interrupted.",
            ),
          );
        }
      },
      () => undefined,
    );
  });
}

async function downloadSessionViaOffscreen(
  session: RecordedSession,
  filename: string,
): Promise<void> {
  await ensureOffscreenDocument();
  const json = JSON.stringify(session, null, 2);

  const created = (await chrome.runtime.sendMessage({
    type: "TEACHONCE_OFFSCREEN_CREATE_BLOB",
    json,
  })) as { ok: true; url: string } | { ok: false; error: string } | undefined;

  if (!created || !created.ok || !created.url) {
    throw new Error(
      created && !created.ok
        ? created.error
        : "Offscreen document did not return a Blob URL.",
    );
  }

  const blobUrl = created.url;
  try {
    const downloadId = await chrome.downloads.download({
      url: blobUrl,
      filename,
      saveAs: false,
    });
    if (typeof downloadId !== "number") {
      throw new Error("Chrome did not start the download.");
    }
    await waitForDownload(downloadId);
  } finally {
    await chrome.runtime
      .sendMessage({
        type: "TEACHONCE_OFFSCREEN_REVOKE_BLOB",
        url: blobUrl,
      })
      .catch(() => undefined);
  }
}
