import type { RecordedSession } from "@teachonce/shared";

import { HANDOFF_MESSAGE, SESSION_STORAGE_KEY } from "../config";

/*
 * Runs only on the dashboard origin. When the dashboard tab was opened by the
 * extension with `?handoff=<id>`, read the stored session and postMessage it into
 * the page so the Phase review screen can pick it up. The dashboard and the
 * extension are different origins and cannot share storage directly.
 */
export function runHandoffBridge(): void {
  const wanted = new URLSearchParams(window.location.search).get("handoff");
  if (!wanted) return;

  void chrome.storage.local.get(SESSION_STORAGE_KEY).then((store) => {
    const session = store[SESSION_STORAGE_KEY] as RecordedSession | undefined;
    if (!session || session.id !== wanted) return;
    window.postMessage({ type: HANDOFF_MESSAGE, session }, window.location.origin);
  });
}
