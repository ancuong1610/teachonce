import type { RecordedSession } from "@teachonce/shared";

import {
  ENABLED_STORAGE_KEY,
  HANDOFF_MESSAGE,
  PENDING_WORKFLOW_KEY,
  PREPARED_MESSAGE,
  PREPARE_MESSAGE,
  SESSION_STORAGE_KEY,
} from "../config";

/*
 * Runs only on the dashboard origin. When the dashboard tab was opened by the
 * extension with `?handoff=<id>`, read the stored session and postMessage it into
 * the page so the Phase review screen can pick it up. The dashboard and the
 * extension are different origins and cannot share storage directly.
 */
export function runHandoffBridge(): void {
  listenForPrepare();

  const wanted = new URLSearchParams(window.location.search).get("handoff");
  if (!wanted) return;

  void chrome.storage.local.get(SESSION_STORAGE_KEY).then((store) => {
    const session = store[SESSION_STORAGE_KEY] as RecordedSession | undefined;
    if (!session || session.id !== wanted) return;
    window.postMessage({ type: HANDOFF_MESSAGE, session }, window.location.origin);
  });
}

/*
 * 195:5 "Start creating opens Recorder Ready, not live recording". The dashboard
 * cannot reach the extension on its own, but this script already runs on the
 * dashboard page, so the page asks here. The bridge stores the name and goal,
 * makes sure the overlay is switched on, and answers — no recording starts.
 * Only same-window, same-origin messages are accepted.
 */
function listenForPrepare(): void {
  window.addEventListener("message", (e: MessageEvent) => {
    if (e.source !== window || e.origin !== window.location.origin) return;
    const data = e.data as { type?: string; name?: unknown; goal?: unknown } | null;
    if (data?.type !== PREPARE_MESSAGE) return;
    const name = typeof data.name === "string" ? data.name.slice(0, 200) : "";
    const goal = typeof data.goal === "string" ? data.goal.slice(0, 500) : "";
    if (!name) return;
    void chrome.storage.local
      .set({
        [PENDING_WORKFLOW_KEY]: { name, goal, at: Date.now() },
        [ENABLED_STORAGE_KEY]: true,
      })
      .then(() => window.postMessage({ type: PREPARED_MESSAGE }, window.location.origin));
  });
}
