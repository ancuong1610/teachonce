import type { ExtensionMessage, RecorderState } from "@teachonce/shared";

import { ENABLED_STORAGE_KEY, SESSION_STORAGE_KEY, STATE_STORAGE_KEY } from "./config";

/** Tab currently being recorded, if any. */
let recordingTabId: number | null = null;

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
      startRecording(msg.workflowName).then(sendResponse, (e: Error) =>
        sendResponse({ ok: false, error: e.message }),
      );
      return true; // async response
    }

    case "TEACHONCE_STOP":
    case "TEACHONCE_PHASE_CUT":
    case "TEACHONCE_CAPTURE":
    case "TEACHONCE_RENAME_PHASE":
    case "TEACHONCE_RERECORD":
    case "TEACHONCE_CANCEL_RERECORD": {
      forwardToRecordingTab(msg).then(sendResponse, () => sendResponse({ ok: false }));
      return true;
    }

    case "TEACHONCE_QUERY_STATE": {
      void chrome.storage.local
        .get(STATE_STORAGE_KEY)
        .then((v) => sendResponse(v[STATE_STORAGE_KEY] ?? IDLE_STATE));
      return true;
    }

    case "TEACHONCE_STATE": {
      // From the content script — mirror into storage for the side panel.
      void chrome.storage.local.set({ [STATE_STORAGE_KEY]: msg.state });
      if (msg.state.status !== "idle") recordingTabId = sender.tab?.id ?? recordingTabId;
      return false;
    }

    case "TEACHONCE_SESSION": {
      recordingTabId = null;
      const s = msg.session;
      const phases = s.phases.map((p, i) => {
        const next = s.phases[i + 1]?.at ?? s.endedAt;
        const shots = s.captures.filter((c) => c.phaseId === p.id);
        return {
          id: p.id,
          index: i + 1,
          title: p.title,
          captureCount: shots.length,
          durationMs: Math.max(0, next - p.at),
          thumbs: shots.map((c) => c.thumb),
        };
      });
      void chrome.storage.local.set({
        [SESSION_STORAGE_KEY]: s,
        [STATE_STORAGE_KEY]: { ...IDLE_STATE, phases, workflowName: s.workflowName },
      });
      return false;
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

  recordingTabId = tab.id;
  const msg = { type: "TEACHONCE_START", workflowName } satisfies ExtensionMessage;

  try {
    await chrome.tabs.sendMessage(tab.id, msg);
    return { ok: true };
  } catch {
    // Not injected yet — inject, then retry once.
  }

  try {
    await ensureContentScript(tab.id);
    await sendWhenReady(tab.id, msg);
    return { ok: true };
  } catch (e) {
    recordingTabId = null;
    await chrome.storage.local.set({ [STATE_STORAGE_KEY]: IDLE_STATE });
    return {
      ok: false,
      error: `Could not attach to “${tab.title ?? tab.url}”. Reload that tab and try again. (${
        e instanceof Error ? e.message : String(e)
      })`,
    };
  }
}

async function forwardToRecordingTab(
  msg: ExtensionMessage,
): Promise<{ ok: boolean; error?: string }> {
  const tabId = recordingTabId ?? (await findActiveTab())?.id;
  if (tabId == null) return { ok: false, error: "No tab is being recorded." };
  try {
    await chrome.tabs.sendMessage(tabId, msg);
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}
