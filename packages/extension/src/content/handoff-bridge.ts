import {
  PENDING_WORKFLOW_KEY,
  PREPARED_MESSAGE,
  PREPARE_MESSAGE,
} from "../config";

/*
 * Runs only on the dashboard origin.
 *
 * Raw recordings NEVER leave the extension or go to any web page. This bridge
 * only handles the "Start creating" prepare request from the dashboard.
 */
export function runHandoffBridge(): void {
  listenForPrepare();
}

function listenForPrepare(): void {
  window.addEventListener("message", (e: MessageEvent) => {
    if (e.source !== window || e.origin !== window.location.origin) return;
    const data = e.data as { type?: string; name?: unknown; url?: unknown } | null;
    if (data?.type !== PREPARE_MESSAGE) return;
    const name = typeof data.name === "string" ? data.name.slice(0, 200) : "";
    const url = typeof data.url === "string" && /^https?:\/\//i.test(data.url) ? data.url : "";
    if (!name) return;
    void chrome.storage.local
      .set({
        [PENDING_WORKFLOW_KEY]: { name, at: Date.now() },
      })
      .then(() => {
        if (url) {
          void chrome.runtime
            .sendMessage({ type: "TEACHONCE_OPEN_START", url })
            ?.catch(() => undefined);
        }
        window.postMessage({ type: PREPARED_MESSAGE }, window.location.origin);
      });
  });
}
