import { createRoot, type Root } from "react-dom/client";

import { DASHBOARD_ORIGIN } from "../config";
import type { ExtensionMessage } from "@teachonce/shared";
import { FrameRecorder } from "./frameRecorder";
import overlayCss from "./overlay.css?inline";
import { Overlay } from "./Overlay";
import { runHandoffBridge } from "./handoff-bridge";

/*
 * Injected in every frame of every page.
 * - On the dashboard origin (top frame): act as the handoff bridge and mount
 *   the toolbar (do NOT record the dashboard with FrameRecorder).
 * - Everywhere else: start a FrameRecorder (per-document rrweb stream).
 * - Mount the Shadow-DOM recorder toolbar in the TOP frame only.
 */
let overlayRoot: Root | null = null;
let frameRecorder: FrameRecorder | null = null;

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

function isOverlayEventTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Node)) return false;
  const host = document.getElementById("teachonce-overlay-host");
  if (!host) return false;
  if (host === target || host.contains(target)) return true;
  const root = target.getRootNode?.();
  return Boolean(root instanceof ShadowRoot && root.host === host);
}

function installDashboardAutoCaptureHints(): void {
  const sendHint = (trigger: "click" | "enter") => {
    void chrome.runtime
      ?.sendMessage({
        type: "TEACHONCE_AUTO_CAPTURE_HINT",
        trigger,
      } satisfies ExtensionMessage)
      ?.catch(() => undefined);
  };
  window.addEventListener(
    "click",
    (e) => {
      if (!e.isTrusted || isOverlayEventTarget(e.target)) return;
      sendHint("click");
    },
    true,
  );
  window.addEventListener(
    "keydown",
    (e) => {
      if (!e.isTrusted || e.key !== "Enter" || isOverlayEventTarget(e.target)) return;
      sendHint("enter");
    },
    true,
  );
}

function boot(): void {
  const g = globalThis as { __teachonceFrameBooted?: boolean };
  if (g.__teachonceFrameBooted) return;
  g.__teachonceFrameBooted = true;

  const isTopFrame = window === window.top;
  if (isTopFrame && window.location.origin === DASHBOARD_ORIGIN) {
    runHandoffBridge();
    installDashboardAutoCaptureHints();
    mountOverlay();
    return;
  }

  // Every document (top frame and every iframe, including cross-origin) runs
  // its own independent rrweb recorder managed by the background worker.
  if (!frameRecorder) {
    frameRecorder = new FrameRecorder();
    frameRecorder.start();
  }

  // The toolbar is shown in the top frame only.
  if (!isTopFrame) return;

  mountOverlay();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", boot, { once: true });
} else {
  boot();
}
