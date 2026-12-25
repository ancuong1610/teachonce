import {
  PRIVACY_DEFAULTS,
  RRWEB_EVENT_CUSTOM,
  toOrigin,
  type ExtensionMessage,
  type LivePhase,
  type PhaseMarker,
  type RecordedSession,
  type RecorderState,
} from "@teachonce/shared";

import {
  BACKEND_URL,
  CLEANED_SESSION_STORAGE_KEY,
  DASHBOARD_URL,
  DASHBOARD_ORIGIN,
  NOTICE_STORAGE_KEY,
  REVIEW_LAYER_IFRAME_ID,
  SAVED_SESSION_ID_KEY,
  SEND_STATE_STORAGE_KEY,
  STATE_STORAGE_KEY,
  removedCapturesStorageKey,
  PENDING_WORKFLOW_KEY,
  reviewDraftStorageKey,
} from "./config";
import { removeAllReviewLayers } from "./layer/controller";
import {
  MAX_RECORDING_DURATION_MS,
  addCapture,
  appendStreamBatch,
  createRecording,
  deleteOtherRecordings,
  deleteRecording,
  getActiveRecording,
  getLatestStoppedRecording,
  listCaptures,
  listStreamMetas,
  pruneNonInteractedStreams,
  updateRecording,
  type StoredRecording,
} from "./recordingDb";
import { IDLE_SEND_STATE, runSendFlow, type SendState } from "./sendFlow";
import { normalizeStaleSendingState } from "./sessionStorage";
import { errorMessage, uploadRecording } from "./upload";

const OFFSCREEN_PATH = "src/offscreen/index.html";
const RECORDABLE = /^https?:/i;
const STOP_FLUSH_TIMEOUT_MS = 3_000;
export const STOP_CAPTURE_TIMEOUT_MS = 1_500;
export const STOP_PANEL_SETTLE_MS = 300;
const DURATION_ALARM_NAME = "teachonce-duration-limit";
export const AUTO_CAPTURE_DELAY_MS = 800;
export const AUTO_CAPTURE_MIN_INTERVAL_MS = 1_200;
export const MAX_AUTO_CAPTURES = 40;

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
  hosts: [],
};

const uid = () =>
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID().slice(0, 12)
    : Math.random().toString(36).slice(2, 14);

/** Known (tabId, frameId) pairs that participated in each active recording. */
const knownFrames = new Map<string, Map<string, { tabId: number; frameId: number }>>();

/** Per-recording auto-capture throttling, cap, and pending timer. */
const lastAutoCaptureAt = new Map<string, number>();
const autoCaptureCounts = new Map<string, number>();
const pendingAutoTimers = new Map<string, ReturnType<typeof setTimeout>>();

function clearAutoCaptureTimer(recordingId: string): void {
  const timer = pendingAutoTimers.get(recordingId);
  if (timer !== undefined) {
    clearTimeout(timer);
    pendingAutoTimers.delete(recordingId);
  }
}

function clearAutoCaptureState(recordingId: string): void {
  clearAutoCaptureTimer(recordingId);
  lastAutoCaptureAt.delete(recordingId);
  autoCaptureCounts.delete(recordingId);
}

/** Guard against overlapping start, stop, discard, or send flows. */
let lifecycleQueue: Promise<unknown> = Promise.resolve();
let stopPendingCount = 0;
let sendInFlight: Promise<SendState> | null = null;

/* A call into a page can stay unsettled for ever (a sleeping or frozen tab), and
   a queued task that waits on one keeps Stop from ever getting its turn. So each
   such call has its own limit. The queues have none: a task given up on would
   keep running and could overwrite what the next one wrote. */
const TAB_CALL_TIMEOUT_MS = 2_000;
const SHOT_TIMEOUT_MS = 5_000;

function within<T>(work: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("The browser did not answer in time.")), ms);
    work.then(resolve, reject).finally(() => clearTimeout(timer));
  });
}

function withLifecycleLock<T>(fn: () => Promise<T>): Promise<T> {
  const run = lifecycleQueue.then(fn, fn);
  lifecycleQueue = run.then(
    () => undefined,
    () => undefined,
  );
  return run;
}

/** Serialize all screenshot captures (auto + manual + shot) so overlay visibility never races. */
let captureQueue: Promise<unknown> = Promise.resolve();

function withCaptureLock<T>(fn: () => Promise<T>): Promise<T> {
  const run = captureQueue.then(fn, fn);
  captureQueue = run.then(
    () => undefined,
    () => undefined,
  );
  return run;
}

function recordKnownFrame(recordingId: string, tabId: number, frameId: number): void {
  let frames = knownFrames.get(recordingId);
  if (!frames) {
    frames = new Map();
    knownFrames.set(recordingId, frames);
  }
  frames.set(`${tabId}:${frameId}`, { tabId, frameId });
}

function originToHost(origin: string): string {
  if (!origin) return "";
  try {
    return new URL(origin).hostname;
  } catch {
    return "";
  }
}

function buildSlimPhases(
  phases: PhaseMarker[],
  captureCounts: Map<string, number>,
  endAt: number,
): LivePhase[] {
  return phases.map((p, i) => {
    const next = phases[i + 1]?.at ?? endAt;
    return {
      id: p.id,
      index: i + 1,
      title: p.title,
      captureCount: captureCounts.get(p.id) ?? 0,
      durationMs: Math.max(0, next - p.at),
      thumbs: [],
    };
  });
}

async function buildStateFromRecording(rec: StoredRecording): Promise<RecorderState> {
  const [captures, streams] = await Promise.all([
    listCaptures(rec.id),
    listStreamMetas(rec.id),
  ]);
  const counts = new Map<string, number>();
  for (const c of captures) {
    counts.set(c.phaseId, (counts.get(c.phaseId) ?? 0) + 1);
  }
  const hosts = [...new Set(streams.filter((s) => s.interacted && s.host).map((s) => s.host))].sort();
  const endAt = rec.endedAt ?? Date.now();
  return {
    status: rec.status === "recording" ? "recording" : "idle",
    eventCount: rec.eventCount,
    phaseCount: rec.phases.length,
    captureCount: captures.length,
    startedAt: rec.status === "recording" ? rec.startedAt : null,
    countdownValue: 0,
    countdownLabel: "",
    phases: buildSlimPhases(rec.phases, counts, endAt),
    activePhaseId: rec.status === "recording" ? (rec.phases[rec.phases.length - 1]?.id ?? null) : null,
    workflowName: rec.workflowName,
    hosts,
  };
}

async function mirrorState(state: RecorderState): Promise<void> {
  await chrome.storage.local.set({ [STATE_STORAGE_KEY]: state });
}

async function syncStateFromDb(): Promise<RecorderState> {
  const active = await getActiveRecording();
  if (active) {
    const st = await buildStateFromRecording(active);
    await mirrorState(st);
    ensureDurationWatch(active.startedAt);
    return st;
  }
  stopDurationWatch();
  const stopped = await getLatestStoppedRecording();
  if (stopped) {
    const st = await buildStateFromRecording(stopped);
    await chrome.storage.local.set({
      [STATE_STORAGE_KEY]: st,
      [SAVED_SESSION_ID_KEY]: stopped.id,
    });
    return st;
  }
  await mirrorState(IDLE_STATE);
  return IDLE_STATE;
}

function ensureDurationWatch(startedAt: number): void {
  const when = Math.max(Date.now() + 1_000, startedAt + MAX_RECORDING_DURATION_MS);
  void chrome.alarms?.create(DURATION_ALARM_NAME, { when });
}

function stopDurationWatch(): void {
  void chrome.alarms?.clear(DURATION_ALARM_NAME);
}

chrome.alarms?.onAlarm?.addListener((alarm) => {
  if (alarm.name !== DURATION_ALARM_NAME) return;
  void (async () => {
    await startupReady;
    const active = await getActiveRecording();
    if (!active) {
      stopDurationWatch();
      return;
    }
    if (Date.now() - active.startedAt >= MAX_RECORDING_DURATION_MS) {
      await stopRecording("duration_limit");
    } else {
      ensureDurationWatch(active.startedAt);
    }
  })();
});

async function recoverOnStartup(): Promise<void> {
  try {
    await chrome.storage.local.remove("teachonce:last-session");
  } catch {
    /* ignore legacy cleanup errors */
  }
  try {
    if (!sendInFlight) {
      const store = await chrome.storage.local.get(SEND_STATE_STORAGE_KEY);
      const current = store[SEND_STATE_STORAGE_KEY] as SendState | undefined;
      const recovered = normalizeStaleSendingState(current);
      if (recovered) {
        await chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: recovered });
      }
    }
  } catch {
    /* ignore startup read errors */
  }
  try {
    await syncStateFromDb();
  } catch {
    /* ignore startup db errors */
  }
}
const startupReady: Promise<void> = recoverOnStartup();

void chrome.sidePanel?.setPanelBehavior?.({ openPanelOnActionClick: false })?.catch(() => undefined);

/* A tab opened before the extension was loaded has no toolbar yet, and some
   pages never allow one: say so on the icon instead of doing nothing. */
async function showToolbar(tabId: number): Promise<boolean> {
  const show = () =>
    chrome.tabs.sendMessage(tabId, { type: "TEACHONCE_SHOW_TOOLBAR" }, { frameId: 0 });
  try {
    await show().catch(async () => {
      const files = chrome.runtime.getManifest().content_scripts?.[0]?.js ?? [];
      await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, files });
      await new Promise((done) => setTimeout(done, 300));
      await show();
    });
    await chrome.action.setBadgeText({ tabId, text: "" });
    return true;
  } catch {
    await chrome.action.setBadgeText({ tabId, text: "!" }).catch(() => undefined);
    await chrome.action
      .setTitle({ tabId, title: "TeachOnce cannot work on this page. Try another page." })
      .catch(() => undefined);
    return false;
  }
}

/* A workflow named in the library and not recorded yet. */
interface PendingWorkflow {
  name?: string;
  goal?: string;
  at: number;
  /* The tab the toolbar was put on for it. */
  tabId?: number;
}

async function pendingWorkflow(): Promise<PendingWorkflow | null> {
  const store = await chrome.storage.local.get(PENDING_WORKFLOW_KEY);
  const pending = store[PENDING_WORKFLOW_KEY] as PendingWorkflow | undefined;
  return pending && Date.now() - pending.at < 60 * 60_000 ? pending : null;
}

/* A page that loaded after the message was sent asks instead: a toolbar that
   mounted late would otherwise miss it. */
async function toolbarWanted(tab: chrome.tabs.Tab): Promise<boolean> {
  const url = tab.url ?? "";
  if (tab.id === undefined || !/^https?:/.test(url) || url.startsWith(`${DASHBOARD_ORIGIN}/`)) return false;
  const pending = await pendingWorkflow();
  if (!pending) return false;
  if (pending.tabId === undefined) {
    if (!tab.active) return false;
    await chrome.storage.local.set({ [PENDING_WORKFLOW_KEY]: { ...pending, tabId: tab.id } });
    return true;
  }
  return pending.tabId === tab.id;
}

/* The next web page the person goes to gets the toolbar, and keeps it while
   that tab moves on (a sign-in page first, say). Other tabs are left alone. */
async function offerToolbar(tab: chrome.tabs.Tab): Promise<void> {
  const url = tab.url ?? "";
  if (tab.id === undefined || !/^https?:/.test(url) || url.startsWith(`${DASHBOARD_ORIGIN}/`)) return;
  const pending = await pendingWorkflow();
  if (!pending || (pending.tabId !== undefined && pending.tabId !== tab.id)) return;
  await chrome.storage.local.set({ [PENDING_WORKFLOW_KEY]: { ...pending, tabId: tab.id } });
  if (!(await showToolbar(tab.id))) {
    await chrome.storage.local.set({ [PENDING_WORKFLOW_KEY]: pending });
  }
}

const offer = (tab: chrome.tabs.Tab) => void offerToolbar(tab).catch(() => undefined);
chrome.tabs.onActivated?.addListener(({ tabId }) => {
  void chrome.tabs.get(tabId).then(offer).catch(() => undefined);
});
chrome.tabs.onUpdated?.addListener((_tabId, change, tab) => {
  if (change.status === "complete" && tab.active) offer(tab);
});
chrome.windows?.onFocusChanged?.addListener((windowId) => {
  void chrome.tabs
    .query({ active: true, windowId })
    .then(([tab]) => tab && offer(tab))
    .catch(() => undefined);
});

/* The icon opens the side panel, and puts the toolbar on a web page. */
chrome.action?.onClicked.addListener((tab) => {
  /* First, with no await before it: the click must still count. */
  void chrome.sidePanel?.open({ windowId: tab.windowId })?.catch(() => undefined);
  const url = tab.url ?? "";
  if (tab.id !== undefined && /^https?:/.test(url) && !url.startsWith(`${DASHBOARD_ORIGIN}/`)) {
    void showToolbar(tab.id);
  }
});

chrome.runtime.onInstalled.addListener(() => {
  void injectIntoOpenTabs();
});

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
        : within(
            chrome.scripting.executeScript({ target: { tabId: t.id, allFrames: true }, files }),
            TAB_CALL_TIMEOUT_MS,
          ).catch(() => undefined),
    ),
  );
}

async function broadcastToAllTabs(msg: ExtensionMessage): Promise<void> {
  const tabs = await chrome.tabs
    .query({ url: ["http://*/*", "https://*/*"] })
    .catch(() => [] as chrome.tabs.Tab[]);
  await Promise.all(
    tabs.map((t) =>
      t.id == null
        ? undefined
        : within(chrome.tabs.sendMessage(t.id, msg), TAB_CALL_TIMEOUT_MS).catch(() => undefined),
    ),
  );
}

async function findActiveTab(senderTab?: chrome.tabs.Tab): Promise<chrome.tabs.Tab | undefined> {
  if (senderTab?.id != null && senderTab.url && RECORDABLE.test(senderTab.url)) {
    return senderTab;
  }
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

async function stopFramesAndWait(recordingId: string): Promise<number> {
  const targets = new Map<string, { tabId: number; frameId: number }>();

  const tracked = knownFrames.get(recordingId);
  if (tracked) {
    for (const [k, v] of tracked) targets.set(k, v);
  }

  const metas = await listStreamMetas(recordingId).catch(() => []);
  for (const m of metas) {
    targets.set(`${m.tabId}:${m.frameId}`, { tabId: m.tabId, frameId: m.frameId });
  }

  const openTabs = await chrome.tabs
    .query({ url: ["http://*/*", "https://*/*"] })
    .catch(() => [] as chrome.tabs.Tab[]);

  const msg: ExtensionMessage = {
    type: "TEACHONCE_RECORDING_STOPPED",
    recordingId,
  };

  if (targets.size === 0 && openTabs.length === 0) return 0;

  let unanswered = 0;
  const pending = [...targets.values()].map(({ tabId, frameId }) => {
    let answered = false;
    const req = chrome.tabs
      .sendMessage(tabId, msg, { frameId })
      .then(() => {
        answered = true;
      })
      .catch(() => {
        // Tab or frame navigated away / closed; its pagehide already flushed.
        answered = true;
      });
    return { req, isAnswered: () => answered };
  });

  // Also broadcast without frameId so frames unknown after a service worker
  // restart (including iframes) are told to stop as well.
  const broadcastReqs = openTabs
    .filter((t): t is chrome.tabs.Tab & { id: number } => t.id != null)
    .map((t) => chrome.tabs.sendMessage(t.id, msg).catch(() => undefined));

  await Promise.race([
    Promise.all([...pending.map((p) => p.req), ...broadcastReqs]),
    new Promise<void>((resolve) => setTimeout(resolve, STOP_FLUSH_TIMEOUT_MS)),
  ]);

  for (const p of pending) {
    if (!p.isAnswered()) unanswered += 1;
  }
  return unanswered;
}

async function startRecording(
  workflowName?: string,
): Promise<{ ok: boolean; error?: string; recordingId?: string }> {
  return withLifecycleLock(async () => {
    const existing = await getActiveRecording();
    if (existing) {
      return { ok: true, recordingId: existing.id };
    }

    // Remove any open review layer before starting/taking the first screenshot.
    await within(removeAllReviewLayers(), TAB_CALL_TIMEOUT_MS).catch(() => undefined);

    // Clear any leftover review draft from an older session when starting fresh.
    try {
      const store = await chrome.storage.local.get(SAVED_SESSION_ID_KEY);
      const prevSavedId = store[SAVED_SESSION_ID_KEY] as string | undefined;
      if (prevSavedId) {
        await chrome.storage.local.remove([
          reviewDraftStorageKey(prevSavedId),
          removedCapturesStorageKey(prevSavedId),
        ]);
      }
    } catch {
      /* ignore */
    }

    const startedAt = Date.now();
    const recordingId = uid();
    const pending = await pendingWorkflow().catch(() => null);
    if (pending) {
      await chrome.storage.local
        .set({
          [reviewDraftStorageKey(recordingId)]: {
            redactions: {},
            removedLabels: [],
            taskDescription: pending.goal ?? "",
          },
        })
        .catch(() => undefined);
      await chrome.storage.local.remove(PENDING_WORKFLOW_KEY).catch(() => undefined);
    }
    const rec: StoredRecording = {
      id: recordingId,
      version: "1.0",
      workflowName: workflowName?.trim() || pending?.name || "Untitled task",
      href: "",
      status: "recording",
      startedAt,
      endedAt: null,
      phases: [{ id: uid(), at: startedAt, title: "Open the first screen" }],
      customEvents: [],
      rawBytes: 0,
      eventCount: 0,
      batchWarnings: [],
      privacy: { ...PRIVACY_DEFAULTS },
    };

    await createRecording(rec);
    ensureDurationWatch(startedAt);

    await chrome.storage.local.remove(NOTICE_STORAGE_KEY);
    await chrome.storage.local.set({
      [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE,
      [STATE_STORAGE_KEY]: await buildStateFromRecording(rec),
    });

    /* Tell the open tabs at once, so one slow tab costs no one their first
       clicks; then add the content script where it is missing and tell again. */
    const startedMessage: ExtensionMessage = {
      type: "TEACHONCE_RECORDING_STARTED",
      recordingId,
      workflowName: rec.workflowName,
      startedAt,
    };
    await broadcastToAllTabs(startedMessage);
    await injectIntoOpenTabs();
    await broadcastToAllTabs(startedMessage);

    void takeAutoCapture(recordingId);

    return { ok: true, recordingId };
  });
}

async function stopRecording(
  stopReason?: "duration_limit" | "size_limit",
  opts?: { waitForPanelSettle?: boolean },
): Promise<{ ok: boolean; error?: string; recordingId?: string }> {
  stopPendingCount += 1;
  try {
    return await withLifecycleLock(async () => {
      const active = await getActiveRecording();
      if (!active) {
        await syncStateFromDb();
        return { ok: false, error: "No recording is running." };
      }

      clearAutoCaptureTimer(active.id);
      stopDurationWatch();

      // When Stop opened the side panel, wait briefly so the page layout
      // settles before taking the final pre-stop screenshot.
      if (opts?.waitForPanelSettle) {
        await new Promise<void>((resolve) =>
          setTimeout(resolve, STOP_PANEL_SETTLE_MS),
        );
      }

      // Best-effort auto screenshot just before stop finalises, capped at STOP_CAPTURE_TIMEOUT_MS.
      let preStopExpired = false;
      let preStopTimer: ReturnType<typeof setTimeout> | undefined;
      await Promise.race([
        takeAutoCapture(active.id, undefined, undefined, {
          ignoreStopPending: true,
          isExpired: () => preStopExpired,
        }),
        new Promise<void>((resolve) => {
          preStopTimer = setTimeout(() => {
            preStopExpired = true;
            resolve();
          }, STOP_CAPTURE_TIMEOUT_MS);
        }),
      ]);
      if (preStopTimer !== undefined) clearTimeout(preStopTimer);

      const endedAt = Date.now();

      // Ask every known frame of every tab to flush its final batch and reply.
      // Wait at most 3 seconds.
      const unansweredFrames = await stopFramesAndWait(active.id);
      knownFrames.delete(active.id);
      clearAutoCaptureState(active.id);

      // Mark stopped after flush wait so final batches are accepted.
      const updated = await updateRecording(active.id, (rec) => {
        rec.status = "stopped";
        rec.endedAt = endedAt;
        if (stopReason) rec.stopReason = stopReason;
        return rec;
      });
      const finalRec = updated ?? { ...active, status: "stopped" as const, endedAt, stopReason };

      // Drop streams with no trusted user click/input without reading their batches.
      const hosts = await pruneNonInteractedStreams(finalRec.id);
      // Delete any older raw recordings now that this new recording is saved.
      await deleteOtherRecordings(finalRec.id);

      const state = await buildStateFromRecording(finalRec);
      state.status = "idle";
      state.startedAt = null;
      state.activePhaseId = null;
      state.hosts = hosts;

      await chrome.storage.local.remove(CLEANED_SESSION_STORAGE_KEY);
      const updates: Record<string, unknown> = {
        [SAVED_SESSION_ID_KEY]: finalRec.id,
        [STATE_STORAGE_KEY]: state,
        [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE,
      };

      const noticeParts: string[] = [];
      if (stopReason === "duration_limit") {
        noticeParts.push(
          "Recording reached the 60-minute limit and stopped. What was recorded is saved.",
        );
      } else if (stopReason === "size_limit") {
        noticeParts.push(
          "Recording reached the 200 MB limit and stopped. What was recorded is saved.",
        );
      }
      if (unansweredFrames > 0) {
        noticeParts.push(
          `${unansweredFrames} frame${unansweredFrames === 1 ? "" : "s"} did not answer before stopping — the very last events may be missing.`,
        );
      }
      if (noticeParts.length > 0) {
        updates[NOTICE_STORAGE_KEY] = noticeParts.join(" ");
      } else {
        await chrome.storage.local.remove(NOTICE_STORAGE_KEY);
      }

      await chrome.storage.local.set(updates);
      return { ok: true, recordingId: finalRec.id };
    });
  } finally {
    stopPendingCount -= 1;
  }
}

async function handlePhaseCut(): Promise<{ ok: boolean; error?: string }> {
  const active = await getActiveRecording();
  if (!active) return { ok: false, error: "No recording is running." };

  const at = Date.now();
  const marker: PhaseMarker = {
    id: uid(),
    at,
    title: `Step ${active.phases.length + 1}`,
  };
  const updated = await updateRecording(active.id, (rec) => {
    rec.phases.push(marker);
    rec.customEvents.push({
      type: RRWEB_EVENT_CUSTOM,
      timestamp: at,
      data: { tag: "teachonce-phase-cut", payload: { id: marker.id, title: marker.title } },
    });
    return rec;
  });
  if (!updated) return { ok: false, error: "No recording is running." };

  await mirrorState(await buildStateFromRecording(updated));
  void takeAutoCapture(updated.id);
  return { ok: true };
}

async function handleRenamePhase(
  phaseId: string,
  title: string,
): Promise<{ ok: boolean; error?: string }> {
  const trimmed = title.trim();
  if (!trimmed) return { ok: false, error: "Phase title cannot be empty." };

  const active = await getActiveRecording();
  const target = active ?? (await getLatestStoppedRecording());
  if (!target) return { ok: false, error: "No recording to rename." };

  const updated = await updateRecording(target.id, (rec) => {
    rec.phases = rec.phases.map((p) => (p.id === phaseId ? { ...p, title: trimmed } : p));
    return rec;
  });
  if (!updated) return { ok: false, error: "No recording to rename." };

  await mirrorState(await buildStateFromRecording(updated));
  return { ok: true };
}

async function tabHasVisiblePasswordField(tabId: number): Promise<boolean> {
  try {
    const results = await within(chrome.scripting.executeScript({
      target: { tabId, allFrames: true },
      func: () => {
        const selector = [
          'input[type="password"]',
          'input[autocomplete*="passw" i]',
          'input[name*="passw" i]',
          'input[id*="passw" i]',
          'input[autocomplete*="one-time-code" i]',
        ].join(",");
        const adIframePattern =
          /(doubleclick|googlesyndication|google-analytics|googletagmanager|adservice|adsystem|amazon-adsystem|facebook\.com\/tr|analytics|\/ads?\b|[?&]ads?=)/i;

        const isVisible = (el: HTMLElement, minW = 1, minH = 1): boolean => {
          const style = window.getComputedStyle(el);
          if (style.display === "none" || style.visibility === "hidden") return false;
          if (parseFloat(style.opacity || "1") === 0) return false;
          const rect = el.getBoundingClientRect();
          return rect.width >= minW && rect.height >= minH;
        };

        let opaqueVisibleIframes = 0;
        const visitedRoots = new Set<Document | ShadowRoot>();

        const scanRoot = (root: Document | ShadowRoot): boolean => {
          if (visitedRoots.has(root)) return false;
          visitedRoots.add(root);

          const inputs = root.querySelectorAll(selector);
          for (const el of inputs) {
            if (el instanceof HTMLElement && isVisible(el)) return true;
          }

          const all = root.querySelectorAll("*");
          for (const el of all) {
            if (el instanceof HTMLElement && el.shadowRoot) {
              if (scanRoot(el.shadowRoot)) return true;
            }
            if (el.tagName === "IFRAME" && el instanceof HTMLIFrameElement) {
              if (!isVisible(el, 150, 100)) continue;
              let accessibleDoc: Document | null = null;
              try {
                accessibleDoc = el.contentDocument;
              } catch {
                accessibleDoc = null;
              }
              if (accessibleDoc) {
                if (scanRoot(accessibleDoc)) return true;
              } else {
                const src = el.getAttribute("src") ?? "";
                if (!adIframePattern.test(src)) {
                  opaqueVisibleIframes += 1;
                }
              }
            }
          }
          return false;
        };

        const hasPassword = scanRoot(document);
        return { hasPassword, opaqueVisibleIframes };
      },
    }), TAB_CALL_TIMEOUT_MS);
    if (!Array.isArray(results) || results.length === 0) return true;

    let totalOpaqueVisibleIframes = 0;
    for (const r of results) {
      // Fail closed if any frame returned no result.
      if (!r || r.result === undefined || r.result === null) return true;
      if (typeof r.result === "boolean") {
        if (r.result) return true;
        continue;
      }
      if (typeof r.result === "object") {
        const res = r.result as { hasPassword?: unknown; opaqueVisibleIframes?: unknown };
        if (Boolean(res.hasPassword)) return true;
        if (typeof res.opaqueVisibleIframes === "number" && res.opaqueVisibleIframes > 0) {
          totalOpaqueVisibleIframes += res.opaqueVisibleIframes;
        }
        continue;
      }
      return true;
    }

    // If a visible non-ad cross-origin iframe could not be checked (no frame result returned for it), fail closed.
    if (results.length < 1 + totalOpaqueVisibleIframes) {
      return true;
    }
    return false;
  } catch {
    // Fail closed: skip capture if the password-field check fails.
    return true;
  }
}

async function setOverlayVisibility(tabId: number, visible: boolean): Promise<boolean> {
  try {
    const ran = await within(chrome.scripting.executeScript({
      target: { tabId, allFrames: false },
      func: async (vis: boolean, layerId: string) => {
        document.querySelectorAll<HTMLElement>("#teachonce-overlay-host").forEach((host) => {
          host.style.setProperty("visibility", vis ? "visible" : "hidden", "important");
          host.style.setProperty("opacity", vis ? "1" : "0", "important");
        });
        const layer = document.getElementById(layerId);
        if (layer) {
          layer.style.setProperty("visibility", vis ? "visible" : "hidden", "important");
        }
        if (!vis) {
          /* "not-painted" when the page never did: the toolbar may still be on screen. */
          return await new Promise<string>((resolve) => {
            let settled = false;
            const done = (state: string) => {
              if (settled) return;
              settled = true;
              resolve(state);
            };
            const timer = setTimeout(() => done("not-painted"), 600);
            requestAnimationFrame(() =>
              requestAnimationFrame(() => {
                clearTimeout(timer);
                /* The picture is taken from the screen, which lags the page. */
                setTimeout(() => done("painted"), 150);
              }),
            );
          });
        }
      },
      args: [visible, REVIEW_LAYER_IFRAME_ID],
    }), TAB_CALL_TIMEOUT_MS);
    return (ran?.[0]?.result as unknown) !== "not-painted";
  } catch {
    return false;
  }
}

/* Nothing of ours may be in a picture: if it cannot be hidden, take none. */
async function hideOverlayForCapture(tabId: number): Promise<void> {
  if (!(await setOverlayVisibility(tabId, false))) {
    throw new Error("The screenshot was skipped: the toolbar could not be hidden.");
  }
}

async function captureVisibleForTab(
  tabId: number,
  windowId: number,
): Promise<{ dataUrl: string; viewport: { width: number; height: number } | null }> {
  const tab = await chrome.tabs.get(tabId);
  if (!tab.active) {
    throw new Error("The recorded tab is not in front — bring it back to capture this step.");
  }
  if (tab.windowId !== windowId) {
    throw new Error("The recorded tab moved to a different window — bring it back and capture again.");
  }
  const win = await chrome.windows.get(windowId);
  if (win.focused === false) {
    throw new Error("The recorded window is not focused — click it and capture again.");
  }
  const dataUrl = await within(
    chrome.tabs.captureVisibleTab(windowId, { format: "jpeg", quality: 55 }),
    SHOT_TIMEOUT_MS,
  );
  const afterTab = await chrome.tabs.get(tabId);
  if (!afterTab.active || afterTab.windowId !== windowId) {
    throw new Error("The recorded tab changed while capturing — screenshot discarded.");
  }
  const w = typeof afterTab.width === "number" && afterTab.width > 0 ? afterTab.width : tab.width;
  const h = typeof afterTab.height === "number" && afterTab.height > 0 ? afterTab.height : tab.height;
  const viewport =
    typeof w === "number" && w > 0 && typeof h === "number" && h > 0
      ? { width: w, height: h }
      : null;
  return { dataUrl, viewport };
}

async function takeAutoCapture(
  recordingId: string,
  tabIdArg?: number,
  windowIdArg?: number,
  opts?: { ignoreStopPending?: boolean; isExpired?: () => boolean },
): Promise<boolean> {
  return withCaptureLock(async () => {
    try {
      const ignoreStop = Boolean(opts?.ignoreStopPending);
      const isExpired = opts?.isExpired ?? (() => false);
      if (isExpired() || (!ignoreStop && stopPendingCount > 0)) return false;
      const active = await getActiveRecording();
      if (!active || active.id !== recordingId) return false;

      const count = autoCaptureCounts.get(recordingId) ?? 0;
      if (count >= MAX_AUTO_CAPTURES) return false;

      const now = Date.now();
      const lastAt = lastAutoCaptureAt.get(recordingId) ?? 0;
      if (now - lastAt < AUTO_CAPTURE_MIN_INTERVAL_MS) return false;

      let tabId = tabIdArg;
      let windowId = windowIdArg;
      if (tabId == null || windowId == null) {
        const tab = await findActiveTab();
        if (!tab?.id || tab.windowId == null) return false;
        tabId = tab.id;
        windowId = tab.windowId;
      }

      if (await tabHasVisiblePasswordField(tabId)) return false;

      if (isExpired() || (!ignoreStop && stopPendingCount > 0)) return false;
      const stillActive = await getActiveRecording();
      if (!stillActive || stillActive.id !== recordingId) return false;

      lastAutoCaptureAt.set(recordingId, Date.now());
      try {
        await hideOverlayForCapture(tabId);
        const { dataUrl, viewport } = await captureVisibleForTab(tabId, windowId);
        if (isExpired() || (!ignoreStop && stopPendingCount > 0)) return false;
        const beforeSave = await getActiveRecording();
        if (!beforeSave || beforeSave.id !== recordingId) return false;
        await saveCapture(beforeSave, tabId, dataUrl, viewport);
        autoCaptureCounts.set(recordingId, (autoCaptureCounts.get(recordingId) ?? 0) + 1);
        return true;
      } finally {
        await setOverlayVisibility(tabId, true);
      }
    } catch {
      // Auto screenshots fail silently.
      return false;
    }
  });
}

async function scheduleAutoCaptureHint(senderTab?: chrome.tabs.Tab): Promise<void> {
  if (stopPendingCount > 0) return;
  const active = await getActiveRecording();
  if (!active || stopPendingCount > 0) return;
  const recId = active.id;

  if ((autoCaptureCounts.get(recId) ?? 0) >= MAX_AUTO_CAPTURES) return;
  if (pendingAutoTimers.has(recId)) return;
  if (Date.now() - (lastAutoCaptureAt.get(recId) ?? 0) < AUTO_CAPTURE_MIN_INTERVAL_MS) return;

  const tabId = senderTab?.id;
  const windowId = senderTab?.windowId;
  const timer = setTimeout(() => {
    pendingAutoTimers.delete(recId);
    void takeAutoCapture(recId, tabId, windowId);
  }, AUTO_CAPTURE_DELAY_MS);
  pendingAutoTimers.set(recId, timer);
}

async function saveCapture(
  rec: StoredRecording,
  tabId: number,
  dataUrl: string,
  viewport: { width: number; height: number } | null,
): Promise<string> {
  const at = Date.now();
  const captureId = uid();
  const currentPhase = rec.phases[rec.phases.length - 1];
  const phaseId = currentPhase?.id ?? "";

  await addCapture({
    id: captureId,
    recordingId: rec.id,
    at,
    phaseId,
    thumb: dataUrl,
    meta: {
      tabId,
      viewport,
    },
  });

  const updated = await updateRecording(rec.id, (r) => {
    r.customEvents.push({
      type: RRWEB_EVENT_CUSTOM,
      timestamp: at,
      data: { tag: "teachonce-capture", payload: { id: captureId, phaseId } },
    });
    return r;
  });
  if (updated) {
    await mirrorState(await buildStateFromRecording(updated));
  }

  return captureId;
}

async function handleCapture(
  senderTab?: chrome.tabs.Tab,
): Promise<{ ok: boolean; error?: string; captureId?: string }> {
  return withCaptureLock(async () => {
    if (stopPendingCount > 0) {
      return { ok: false, error: "Recording is stopping." };
    }
    const active = await getActiveRecording();
    if (!active) return { ok: false, error: "No recording is running." };

    const tab = await findActiveTab(senderTab);
    if (!tab?.id || tab.windowId == null) {
      return { ok: false, error: "No tab to capture." };
    }

    if (await tabHasVisiblePasswordField(tab.id)) {
      return { ok: false, error: "Screenshot skipped because a password field is visible." };
    }

    try {
      await hideOverlayForCapture(tab.id);
      const { dataUrl, viewport } = await captureVisibleForTab(tab.id, tab.windowId);
      if (stopPendingCount > 0) {
        return { ok: false, error: "Recording stopped while capturing." };
      }
      const beforeSave = await getActiveRecording();
      if (!beforeSave || beforeSave.id !== active.id) {
        return { ok: false, error: "Recording stopped while capturing." };
      }
      const captureId = await saveCapture(beforeSave, tab.id, dataUrl, viewport);
      return { ok: true, captureId };
    } catch (e) {
      return { ok: false, error: errorMessage(e) };
    } finally {
      await setOverlayVisibility(tab.id, true);
    }
  });
}

async function discardRecording(sessionId: string): Promise<{ ok: boolean; error?: string }> {
  return withLifecycleLock(async () => {
    const active = await getActiveRecording();
    if (active) {
      return { ok: false, error: "Stop the current recording before discarding." };
    }

    const store = await chrome.storage.local.get([SAVED_SESSION_ID_KEY, CLEANED_SESSION_STORAGE_KEY]);
    const savedId = store[SAVED_SESSION_ID_KEY] as string | undefined;
    if (!sessionId || savedId !== sessionId) {
      return { ok: false, error: "No matching recording found to discard." };
    }

    await deleteRecording(sessionId);

    const cleaned = store[CLEANED_SESSION_STORAGE_KEY] as RecordedSession | undefined;
    const toRemove = [
      SAVED_SESSION_ID_KEY,
      removedCapturesStorageKey(sessionId),
      reviewDraftStorageKey(sessionId),
    ];
    if (!cleaned || cleaned.id === sessionId) {
      toRemove.push(CLEANED_SESSION_STORAGE_KEY);
    }
    await within(removeAllReviewLayers(), TAB_CALL_TIMEOUT_MS).catch(() => undefined);
    await chrome.storage.local.remove(toRemove);
    await chrome.storage.local.remove(NOTICE_STORAGE_KEY);
    await chrome.storage.local.set({
      [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE,
      [STATE_STORAGE_KEY]: IDLE_STATE,
    });
    return { ok: true };
  });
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
      await deleteRecording(uploadedSessionId);
      const store = await chrome.storage.local.get([
        SAVED_SESSION_ID_KEY,
        CLEANED_SESSION_STORAGE_KEY,
      ]);
      const savedId = store[SAVED_SESSION_ID_KEY] as string | undefined;
      const cleaned = store[CLEANED_SESSION_STORAGE_KEY] as RecordedSession | undefined;
      const toRemove: string[] = [
        removedCapturesStorageKey(uploadedSessionId),
        reviewDraftStorageKey(uploadedSessionId),
      ];
      if (!cleaned || cleaned.id === uploadedSessionId) {
        toRemove.push(CLEANED_SESSION_STORAGE_KEY);
      }
      if (!savedId || savedId === uploadedSessionId) {
        toRemove.push(SAVED_SESSION_ID_KEY);
      }
      await within(removeAllReviewLayers(), TAB_CALL_TIMEOUT_MS).catch(() => undefined);
      if (toRemove.length > 0) {
        await chrome.storage.local.remove(toRemove);
      }
      if (!savedId || savedId === uploadedSessionId) {
        await mirrorState(IDLE_STATE);
      }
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

chrome.runtime.onMessage.addListener((raw, sender, sendResponse) => {
  const msg = raw as ExtensionMessage | { type?: string; filename?: string };
  if (!msg || typeof msg.type !== "string") return false;

  switch (msg.type) {
    case "TEACHONCE_START": {
      startupReady
        .then(() => startRecording((msg as { workflowName?: string }).workflowName))
        .then(sendResponse, (e: unknown) => sendResponse({ ok: false, error: errorMessage(e) }));
      return true;
    }

    case "TEACHONCE_CHECK_CAPTURE": {
      /* Has anything the person did on this tab reached the recording? */
      void startupReady
        .then(async () => {
          const rec = await getActiveRecording();
          if (!rec || sender.tab?.id == null) return true;
          const metas = await listStreamMetas(rec.id);
          return metas.some((m) => m.tabId === sender.tab!.id && m.interacted);
        })
        .then(
          (captured) => sendResponse({ captured }),
          () => sendResponse({ captured: true }),
        );
      return true;
    }

    case "TEACHONCE_TOOLBAR_READY": {
      void (sender.tab ? toolbarWanted(sender.tab) : Promise.resolve(false)).then(
        (show) => sendResponse({ show }),
        () => sendResponse({ show: false }),
      );
      return true;
    }

    case "TEACHONCE_OPEN_PANEL": {
      /* Directly, with no await first: the click must still count. */
      if (sender.tab) {
        void chrome.sidePanel?.open({ windowId: sender.tab.windowId })?.catch(() => undefined);
      }
      return false;
    }

    case "TEACHONCE_STOP": {
      // Must call chrome.sidePanel.open SYNCHRONOUSLY as a direct method call
      // before any await/then so the user gesture from clicking Stop in the
      // page toolbar is preserved.
      let openedPanel = false;
      if (
        sender.tab &&
        typeof sender.tab.windowId === "number" &&
        typeof chrome.sidePanel?.open === "function"
      ) {
        try {
          const pending = chrome.sidePanel.open({ windowId: sender.tab.windowId });
          openedPanel = true;
          void Promise.resolve(pending).catch(() => undefined);
        } catch {
          openedPanel = false;
        }
      }
      startupReady
        .then(() =>
          stopRecording(undefined, { waitForPanelSettle: openedPanel }),
        )
        .then(sendResponse, (e: unknown) =>
          sendResponse({ ok: false, error: errorMessage(e) }),
        );
      return true;
    }

    case "TEACHONCE_PHASE_CUT": {
      startupReady
        .then(() => handlePhaseCut())
        .then(sendResponse, (e: unknown) => sendResponse({ ok: false, error: errorMessage(e) }));
      return true;
    }

    case "TEACHONCE_CAPTURE": {
      startupReady
        .then(() => handleCapture(sender.tab))
        .then(sendResponse, (e: unknown) => sendResponse({ ok: false, error: errorMessage(e) }));
      return true;
    }

    case "TEACHONCE_AUTO_CAPTURE_HINT": {
      startupReady
        .then(() => scheduleAutoCaptureHint(sender.tab))
        .catch(() => undefined);
      return false;
    }

    case "TEACHONCE_RENAME_PHASE": {
      const m = msg as Extract<ExtensionMessage, { type: "TEACHONCE_RENAME_PHASE" }>;
      startupReady
        .then(() => handleRenamePhase(m.id, m.title))
        .then(sendResponse, (e: unknown) => sendResponse({ ok: false, error: errorMessage(e) }));
      return true;
    }

    case "TEACHONCE_QUERY_STATE": {
      startupReady
        .then(() => syncStateFromDb())
        .then(sendResponse, () => sendResponse(IDLE_STATE));
      return true;
    }

    case "TEACHONCE_QUERY_RECORDING": {
      startupReady
        .then(async () => {
          if (stopPendingCount > 0) {
            return { active: false };
          }
          const rec = await getActiveRecording();
          if (!rec || stopPendingCount > 0) {
            return { active: false };
          }
          if (sender.tab?.id != null) {
            recordKnownFrame(rec.id, sender.tab.id, sender.frameId ?? 0);
          }
          return {
            active: true,
            recordingId: rec.id,
            workflowName: rec.workflowName,
            startedAt: rec.startedAt,
          };
        })
        .then(sendResponse, () => sendResponse({ active: false }));
      return true;
    }

    case "TEACHONCE_STREAM_BATCH": {
      const m = msg as Extract<ExtensionMessage, { type: "TEACHONCE_STREAM_BATCH" }>;
      const tabId = sender.tab?.id;
      const frameId = sender.frameId ?? 0;
      if (tabId == null) {
        sendResponse({ accepted: false, status: "ignored" });
        return false;
      }
      recordKnownFrame(m.recordingId, tabId, frameId);
      // Always prefer the tab's top-page origin (sender.tab.url) so cross-origin
      // iframes never leak their own origin into Meta.href.
      const tabOrigin = sender.tab?.url ? toOrigin(sender.tab.url) : "";
      const topOrigin = tabOrigin || (frameId === 0 ? toOrigin(m.topOrigin) : "");
      const host = originToHost(topOrigin);

      startupReady
        .then(() =>
          appendStreamBatch({
            recordingId: m.recordingId,
            streamId: m.streamId,
            tabId,
            frameId,
            topOrigin,
            host,
            seq: m.seq,
            events: Array.isArray(m.events) ? m.events : [],
            interacted: Boolean(m.interacted),
            startedAt: typeof m.startedAt === "number" ? m.startedAt : Date.now(),
          }),
        )
        .then(
          (res) => {
            if (res.warning) {
              console.warn("[TeachOnce] Stream batch sequence warning:", res.warning);
            }
            // Reply BEFORE triggering stopRecording so the frame can flush its
            // last buffered events without deadlocking on this response.
            sendResponse({ accepted: res.accepted, status: res.status });
            if (res.hitDurationLimit) {
              void stopRecording("duration_limit");
            } else if (res.hitSizeLimit) {
              void stopRecording("size_limit");
            } else if (res.accepted) {
              void withLifecycleLock(async () => {
                if (stopPendingCount > 0) return;
                const active = await getActiveRecording();
                if (active && active.id === m.recordingId) {
                  const st = await buildStateFromRecording(active);
                  await mirrorState(st);
                }
              });
            }
          },
          (e: unknown) => {
            console.warn("[TeachOnce] Failed to store stream batch:", errorMessage(e));
            sendResponse({ accepted: false, status: "ignored" });
          },
        );
      return true;
    }

    case "TEACHONCE_CAPTURE_SHOT": {
      const tabId = sender.tab?.id;
      const windowId = sender.tab?.windowId;
      if (tabId == null || windowId == null) {
        sendResponse({ dataUrl: null, error: "No tab to capture." });
        return true;
      }
      (async () => {
        await startupReady;
        return withCaptureLock(async () => {
          if (stopPendingCount > 0) {
            return { dataUrl: null, error: "Recording is stopping." };
          }
          const active = await getActiveRecording();
          if (!active) {
            return { dataUrl: null, error: "No recording is running." };
          }
          if (await tabHasVisiblePasswordField(tabId)) {
            return {
              dataUrl: null,
              error: "Screenshot skipped because a password field is visible.",
            };
          }
          try {
            await hideOverlayForCapture(tabId);
            const { dataUrl, viewport } = await captureVisibleForTab(tabId, windowId);
            if (stopPendingCount > 0) {
              return { dataUrl: null, error: "Recording stopped while capturing." };
            }
            const beforeSave = await getActiveRecording();
            if (!beforeSave || beforeSave.id !== active.id) {
              return { dataUrl: null, error: "Recording stopped while capturing." };
            }
            await saveCapture(beforeSave, tabId, dataUrl, viewport);
            return { dataUrl };
          } finally {
            await setOverlayVisibility(tabId, true);
          }
        });
      })().then(sendResponse, (e: unknown) =>
        sendResponse({ dataUrl: null, error: errorMessage(e) }),
      );
      return true;
    }

    case "TEACHONCE_DISCARD_RECORDING": {
      const m = msg as Extract<ExtensionMessage, { type: "TEACHONCE_DISCARD_RECORDING" }>;
      startupReady
        .then(() => discardRecording(m.sessionId))
        .then(sendResponse, (e: unknown) => sendResponse({ ok: false, error: errorMessage(e) }));
      return true;
    }

    case "TEACHONCE_UPLOAD_SESSION": {
      const m = msg as Extract<ExtensionMessage, { type: "TEACHONCE_UPLOAD_SESSION" }>;
      startupReady
        .then(() => startSendFlow(m.sessionId))
        .then(sendResponse, (e: unknown) =>
          sendResponse({
            phase: "failed",
            sessionId: m.sessionId,
            error: errorMessage(e),
          } satisfies SendState),
        );
      return true;
    }

    case "TEACHONCE_DOWNLOAD_CLEANED": {
      const filenameArg = (msg as { filename?: string }).filename;
      startupReady
        .then(() => chrome.storage.local.get(CLEANED_SESSION_STORAGE_KEY))
        .then(async (store) => {
          const cleaned = store[CLEANED_SESSION_STORAGE_KEY] as RecordedSession | undefined;
          if (!cleaned) throw new Error("No cleaned recording found in storage.");
          const filename =
            typeof filenameArg === "string" && filenameArg.length > 0
              ? filenameArg
              : `teachonce-recording-${cleaned.id}.json`;
          await downloadSessionViaOffscreen(cleaned, filename);
          sendResponse({ ok: true, filename });
        })
        .catch((e: unknown) => sendResponse({ ok: false, error: errorMessage(e) }));
      return true;
    }

    default:
      return false;
  }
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

    void chrome.downloads.search({ id: downloadId }).then(
      (items) => {
        const item = items[0];
        if (!item) return;
        if (item.state === "complete") finish();
        else if (item.state === "interrupted") {
          finish(
            new Error(
              item.error ? `Download interrupted: ${item.error}` : "Download was interrupted.",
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
