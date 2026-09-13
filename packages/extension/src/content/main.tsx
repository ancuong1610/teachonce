import { createRoot, type Root } from "react-dom/client";

import { DASHBOARD_ORIGIN, ENABLED_STORAGE_KEY } from "../config";
import overlayCss from "./overlay.css?inline";
import { Overlay } from "./Overlay";
import { runHandoffBridge } from "./handoff-bridge";

/*
 * Injected on every page.
 * - On the dashboard origin: act as the handoff bridge (no overlay).
 * - Everywhere else: mount a Shadow-DOM-isolated React root for the recorder
 *   overlay. It renders nothing until the background sends TEACHONCE_START.
 */
let overlayRoot: Root | null = null;

function mountOverlay(): void {
  if (overlayRoot) return;
  /* A host this script did not mount is left over from before the extension
     was reloaded. Its script is gone, so its buttons no longer reach the
     extension — and keeping it meant the fresh script never mounted at all, so
     Start from the side panel had nothing to talk to. Replace it. */
  document.getElementById("teachonce-overlay-host")?.remove();

  /* A custom tag, not a div. Shadow DOM isolates what is inside the host but not
     the host element itself, so page rules such as `div { opacity: .8 }` —
     which example.com has — reached it and dimmed the whole toolbar. No page
     stylesheet targets this tag name. */
  const host = document.createElement("teachonce-overlay");
  host.id = "teachonce-overlay-host";
  // rr-block / rr-ignore keep the overlay itself out of the rrweb recording.
  host.className = "rr-block rr-ignore";
  /* Inline !important beats any page stylesheet for the properties that could
     hide or distort the overlay, should a site style unknown elements broadly. */
  host.style.cssText = [
    "all:initial",
    "position:fixed",
    "inset:0 auto auto 0",
    "width:0",
    "height:0",
    "z-index:2147483647",
    "display:block",
    "opacity:1",
    "visibility:visible",
    "transform:none",
    "filter:none",
    "contain:none",
    "pointer-events:auto",
  ]
    .map((d) => `${d} !important`)
    .join(";");
  (document.body ?? document.documentElement).appendChild(host);

  const shadow = host.attachShadow({ mode: "open" });
  const style = document.createElement("style");
  style.textContent = overlayCss;
  shadow.appendChild(style);

  const mountPoint = document.createElement("div");
  shadow.appendChild(mountPoint);

  overlayRoot = createRoot(mountPoint);
  overlayRoot.render(<Overlay />);
}

/** Take the overlay off the page entirely — no host node, no listeners. */
function unmountOverlay(): void {
  overlayRoot?.unmount();
  overlayRoot = null;
  document.getElementById("teachonce-overlay-host")?.remove();
}

/** Absent or unreadable storage means on: the overlay is opt-out. */
async function isEnabled(): Promise<boolean> {
  try {
    const v = await chrome.storage?.local?.get(ENABLED_STORAGE_KEY);
    return v?.[ENABLED_STORAGE_KEY] !== false;
  } catch {
    return true;
  }
}

function boot(): void {
  if (window.location.origin === DASHBOARD_ORIGIN) {
    runHandoffBridge();
    return;
  }

  // The side panel switch flips this key; every tab follows it live.
  chrome.storage?.onChanged?.addListener((changes, area) => {
    if (area !== "local") return;
    const change = changes[ENABLED_STORAGE_KEY];
    if (!change) return;
    if (change.newValue === false) unmountOverlay();
    else mountOverlay();
  });

  void isEnabled().then((enabled) => {
    if (!enabled) return;
    mountOverlay();

    // Dev/demo affordance: `<url>#teachonce-autostart` begins recording immediately.
    if (window.location.hash.includes("teachonce-autostart")) {
      window.setTimeout(() => {
        window.dispatchEvent(
          new CustomEvent("teachonce:control", {
            detail: { type: "TEACHONCE_START", workflowName: "Demo task" },
          }),
        );
      }, 400);
    }
  });
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot, { once: true });
} else {
  boot();
}
