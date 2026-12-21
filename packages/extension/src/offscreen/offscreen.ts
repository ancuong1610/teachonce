/**
 * Offscreen document used solely to create and revoke Blob URLs for fallback
 * recording downloads that exceed Chrome's 2 MB data: URL limit.
 */

type OffscreenMessage =
  | { type: "TEACHONCE_OFFSCREEN_CREATE_BLOB"; json: string }
  | { type: "TEACHONCE_OFFSCREEN_REVOKE_BLOB"; url: string };

chrome.runtime.onMessage.addListener((raw, _sender, sendResponse) => {
  const msg = raw as OffscreenMessage | undefined;
  if (!msg?.type) return false;

  if (msg.type === "TEACHONCE_OFFSCREEN_CREATE_BLOB") {
    try {
      const blob = new Blob([msg.json], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      sendResponse({ ok: true, url });
    } catch (e) {
      sendResponse({
        ok: false,
        error: e instanceof Error ? e.message : String(e),
      });
    }
    return false;
  }

  if (msg.type === "TEACHONCE_OFFSCREEN_REVOKE_BLOB") {
    try {
      URL.revokeObjectURL(msg.url);
      sendResponse({ ok: true });
    } catch (e) {
      sendResponse({
        ok: false,
        error: e instanceof Error ? e.message : String(e),
      });
    }
    return false;
  }

  return false;
});
