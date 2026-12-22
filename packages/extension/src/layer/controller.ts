import type { RecorderState } from "@teachonce/shared";

import {
  ACTIVE_LAYER_SESSION_KEY,
  REVIEW_LAYER_IFRAME_ID,
  STATE_STORAGE_KEY,
  SEND_STATE_STORAGE_KEY,
} from "../config";

export interface ActiveLayerRecord {
  sessionId: string;
  captureId: string;
  token?: string;
  mode: "iframe" | "tab";
  tabId?: number;
}

let openInFlight: Promise<{ mode: "iframe" | "tab"; tabId?: number }> | null = null;

async function isRecorderIdle(): Promise<boolean> {
  try {
    const store = await chrome.storage.local.get(STATE_STORAGE_KEY);
    const state = store[STATE_STORAGE_KEY] as RecorderState | undefined;
    return !state || state.status === "idle";
  } catch {
    return true;
  }
}

/**
 * Check whether a review layer is currently open for `sessionId`.
 * Clears stale records (e.g. tab closed or iframe removed) so they cannot
 * block sending forever.
 */
export async function isReviewLayerActiveForSession(
  sessionId: string,
): Promise<boolean> {
  if (!sessionId) return false;
  let record: ActiveLayerRecord | undefined;
  try {
    const store = await chrome.storage.session?.get(ACTIVE_LAYER_SESSION_KEY);
    record = store?.[ACTIVE_LAYER_SESSION_KEY] as ActiveLayerRecord | undefined;
  } catch {
    return false;
  }
  if (!record || record.sessionId !== sessionId) return false;

  if (typeof record.tabId === "number") {
    let tabExists = false;
    try {
      const tab = await chrome.tabs.get(record.tabId);
      tabExists = Boolean(tab);
    } catch {
      tabExists = false;
    }
    if (!tabExists) {
      await chrome.storage.session?.remove(ACTIVE_LAYER_SESSION_KEY).catch(() => undefined);
      return false;
    }
    if (record.mode === "iframe") {
      try {
        const res = await chrome.scripting.executeScript({
          target: { tabId: record.tabId, allFrames: false },
          func: (iframeId: string) => Boolean(document.getElementById(iframeId)),
          args: [REVIEW_LAYER_IFRAME_ID],
        });
        if (res?.[0]?.result === false) {
          await chrome.storage.session?.remove(ACTIVE_LAYER_SESSION_KEY).catch(() => undefined);
          return false;
        }
      } catch {
        // Could not inspect tab (e.g. navigated to a restricted page where our iframe cannot live).
        await chrome.storage.session?.remove(ACTIVE_LAYER_SESSION_KEY).catch(() => undefined);
        return false;
      }
    }
  }

  return true;
}

const LAYER_PAGE_PATH = "src/layer/index.html";
const INJECTABLE_URL = /^https?:/i;

function randomToken(): string {
  const bytes = new Uint8Array(18);
  if (typeof crypto !== "undefined" && typeof crypto.getRandomValues === "function") {
    crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

function isLikelyPdfUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return /\.pdf$/i.test(parsed.pathname);
  } catch {
    return false;
  }
}

function isWebStoreUrl(url: string): boolean {
  try {
    const host = new URL(url).hostname;
    return (
      host === "chromewebstore.google.com" ||
      host === "chrome.google.com"
    );
  } catch {
    return false;
  }
}

export async function removeLayerFromTab(tabId: number): Promise<void> {
  try {
    await chrome.scripting.executeScript({
      target: { tabId, allFrames: false },
      func: (iframeId: string) => {
        document.getElementById(iframeId)?.remove();
      },
      args: [REVIEW_LAYER_IFRAME_ID],
    });
  } catch {
    /* tab may be restricted or closed */
  }
}

/**
 * Remove any injected review layer iframe across all tabs and close any
 * fallback layer tab, then clear `chrome.storage.session`.
 */
export async function removeAllReviewLayers(): Promise<void> {
  let prev: ActiveLayerRecord | undefined;
  try {
    const store = await chrome.storage.session?.get(ACTIVE_LAYER_SESSION_KEY);
    prev = store?.[ACTIVE_LAYER_SESSION_KEY] as ActiveLayerRecord | undefined;
  } catch {
    /* ignore */
  }

  try {
    await chrome.storage.session?.remove(ACTIVE_LAYER_SESSION_KEY);
  } catch {
    /* ignore */
  }

  if (prev?.mode === "tab" && typeof prev.tabId === "number") {
    await chrome.tabs.remove(prev.tabId).catch(() => undefined);
  }

  const tabs = await chrome.tabs
    .query({ url: ["http://*/*", "https://*/*"] })
    .catch(() => [] as chrome.tabs.Tab[]);

  const tabIds = new Set<number>();
  if (prev?.mode === "iframe" && typeof prev.tabId === "number") {
    tabIds.add(prev.tabId);
  }
  for (const t of tabs) {
    if (typeof t.id === "number") tabIds.add(t.id);
  }

  await Promise.all([...tabIds].map((id) => removeLayerFromTab(id)));
}

/**
 * Open the review layer for a single screenshot. Ensures only one layer exists
 * at a time across tabs, only opens when the recorder is idle, re-checks idle
 * after injecting/creating the layer, and guards against concurrent opens.
 */
export async function openReviewLayer(
  sessionId: string,
  captureId: string,
): Promise<{ mode: "iframe" | "tab"; tabId?: number }> {
  if (openInFlight) {
    return openInFlight;
  }

  const run = (async (): Promise<{ mode: "iframe" | "tab"; tabId?: number }> => {
    if (!(await isRecorderIdle())) {
      throw new Error("Cannot edit screenshots while recording.");
    }

    /* A box saved after the upload copy is fixed would never be applied. */
    const stored = await chrome.storage.local.get(SEND_STATE_STORAGE_KEY);
    const send = stored?.[SEND_STATE_STORAGE_KEY] as { phase?: string } | undefined;
    if (send?.phase === "sending") {
      throw new Error("Sending now. Pictures cannot be changed.");
    }

    await removeAllReviewLayers();

    if (!(await isRecorderIdle())) {
      throw new Error("Cannot edit screenshots while recording.");
    }

    const token = randomToken();
    const baseUrl = chrome.runtime.getURL(LAYER_PAGE_PATH);

    const [activeTab] = await chrome.tabs
      .query({ active: true, lastFocusedWindow: true })
      .catch(() => [] as chrome.tabs.Tab[]);

    const url = activeTab?.url ?? "";
    const canTryInject =
      typeof activeTab?.id === "number" &&
      INJECTABLE_URL.test(url) &&
      !isWebStoreUrl(url) &&
      !isLikelyPdfUrl(url);

    if (canTryInject && typeof activeTab?.id === "number") {
      const iframeUrl = `${baseUrl}?token=${encodeURIComponent(token)}`;
      const record: ActiveLayerRecord = {
        sessionId,
        captureId,
        token,
        mode: "iframe",
        tabId: activeTab.id,
      };
      await chrome.storage.session.set({ [ACTIVE_LAYER_SESSION_KEY]: record });

      try {
        const results = await chrome.scripting.executeScript({
          target: { tabId: activeTab.id, allFrames: false },
          func: (iframeId: string, src: string) => {
            // Do not inject on top of the browser's built-in PDF viewer.
            if (
              document.contentType === "application/pdf" ||
              document.querySelector('embed[type="application/pdf"]')
            ) {
              return false;
            }
            document.getElementById(iframeId)?.remove();
            const iframe = document.createElement("iframe");
            iframe.id = iframeId;
            iframe.className = "rr-block rr-ignore";
            iframe.src = src;
            iframe.setAttribute("title", "TeachOnce screenshot review");
            iframe.setAttribute("allow", "");
            Object.assign(iframe.style, {
              position: "fixed",
              inset: "0",
              width: "100vw",
              height: "100vh",
              border: "0",
              margin: "0",
              padding: "0",
              background: "transparent",
              zIndex: "2147483647",
              colorScheme: "light",
            });
            (document.documentElement || document.body).appendChild(iframe);
            return true;
          },
          args: [REVIEW_LAYER_IFRAME_ID, iframeUrl],
        });

        if (results?.[0]?.result === true) {
          if (!(await isRecorderIdle())) {
            await removeAllReviewLayers();
            throw new Error("Cannot edit screenshots while recording.");
          }
          return { mode: "iframe", tabId: activeTab.id };
        }
      } catch (e) {
        if (
          e instanceof Error &&
          e.message === "Cannot edit screenshots while recording."
        ) {
          throw e;
        }
        /* fall through to normal tab */
      }
    }

    // Fallback: open the same layer page as a normal browser tab.
    const tabUrl = `${baseUrl}?token=${encodeURIComponent(token)}&mode=tab`;
    const tabRecord: ActiveLayerRecord = {
      sessionId,
      captureId,
      token,
      mode: "tab",
    };
    await chrome.storage.session.set({ [ACTIVE_LAYER_SESSION_KEY]: tabRecord });
    const created = await chrome.tabs.create({ url: tabUrl });
    if (typeof created.id === "number") {
      await chrome.storage.session.set({
        [ACTIVE_LAYER_SESSION_KEY]: { ...tabRecord, tabId: created.id },
      });
    }
    if (!(await isRecorderIdle())) {
      await removeAllReviewLayers();
      throw new Error("Cannot edit screenshots while recording.");
    }
    return { mode: "tab", tabId: created.id };
  })();

  openInFlight = run;
  try {
    return await run;
  } finally {
    if (openInFlight === run) {
      openInFlight = null;
    }
  }
}
