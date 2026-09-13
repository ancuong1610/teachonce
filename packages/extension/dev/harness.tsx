/*
 * Standalone dev harness for the overlay content-script component.
 * Runs it in a normal page with a mocked `chrome` API so it can be developed and
 * screenshotted (or driven headless) without loading the packed extension.
 */
import { createRoot } from "react-dom/client";

import type { RecordedSession } from "@teachonce/shared";

interface ChromeShim {
  runtime: {
    sendMessage: (msg: unknown) => Promise<unknown>;
    onMessage: { addListener: () => void; removeListener: () => void };
  };
}

const w = window as unknown as {
  chrome: ChromeShim;
  __teachonceSession?: RecordedSession;
};

/** 1x1 grey PNG. */
const SHOT_STUB =
  "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==";

w.chrome = {
  runtime: {
    sendMessage: async (msg: unknown) => {
      const m = msg as { type?: string; session?: RecordedSession };
      /* The real background script returns a tab screenshot. Returning null
         here made every capture in the harness take the "Tab not in front"
         path, which hid the confirmation the recorder is supposed to show. A
         1x1 grey PNG is enough to exercise the success path. */
      if (m?.type === "TEACHONCE_CAPTURE_SHOT") return { dataUrl: SHOT_STUB };
      if (m?.type === "TEACHONCE_SESSION" && m.session) {
        w.__teachonceSession = m.session;
        const out = document.getElementById("session-json");
        if (out) out.textContent = JSON.stringify(m.session);
        try {
          localStorage.setItem("teachonce:handoff", JSON.stringify(m.session));
        } catch {
          /* ignore */
        }
      }
      return {};
    },
    onMessage: { addListener: () => {}, removeListener: () => {} },
  },
};

const { Overlay } = await import("../src/content/Overlay");
const overlayCss = (await import("../src/content/overlay.css?inline")).default;

const host = document.createElement("div");
host.id = "teachonce-overlay-host";
document.body.appendChild(host);
const shadow = host.attachShadow({ mode: "open" });
const style = document.createElement("style");
style.textContent = overlayCss;
shadow.appendChild(style);
const mount = document.createElement("div");
shadow.appendChild(mount);
createRoot(mount).render(<Overlay />);

function fire(type: string, extra: Record<string, unknown> = {}) {
  window.dispatchEvent(
    new CustomEvent("teachonce:control", { detail: { type, ...extra } }),
  );
}

document.querySelectorAll<HTMLButtonElement>(".controls button").forEach((btn) => {
  btn.addEventListener("click", () => {
    const type = btn.dataset.msg;
    if (!type) return;
    fire(type, type === "TEACHONCE_START" ? { workflowName: "Demo task" } : {});
  });
});

const hash = window.location.hash;
const params = new URLSearchParams(hash.split("?")[1] ?? "");

if (hash.includes("teachonce-autostart")) {
  setTimeout(() => fire("TEACHONCE_START", { workflowName: "Demo task" }), 300);

  if (params.get("state") === "capture") {
    setTimeout(() => fire("TEACHONCE_CAPTURE"), 700);
  }

  // `auto=full` runs a whole record → phase cut → capture → stop sequence, so a
  // headless run produces a real rrweb session in #session-json.
  if (params.get("auto") === "full") {
    setTimeout(() => fire("TEACHONCE_PHASE_CUT"), 900);
    setTimeout(() => {
      document.body.appendChild(
        Object.assign(document.createElement("p"), { textContent: "step " + Date.now() }),
      );
      fire("TEACHONCE_CAPTURE");
    }, 1400);
    setTimeout(() => fire("TEACHONCE_PHASE_CUT"), 2000);
    setTimeout(() => fire("TEACHONCE_STOP"), 2800);
  }
}
