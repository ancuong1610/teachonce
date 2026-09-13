/*
 * Dev harness for the Phase Review Sidebar (Figma 36:237).
 *
 * The panel talks to chrome.storage, chrome.runtime, chrome.tabs and
 * chrome.downloads. None of those exist on a plain page, so this file installs
 * a stub before the panel is imported and drives it through all six Figma
 * variants. Development only — it is never part of the built extension.
 */
import { StrictMode } from "react";

import "@teachonce/shared/tokens.css";
import { createRoot } from "react-dom/client";

import type { LivePhase, RecorderState } from "@teachonce/shared";

import { ENABLED_STORAGE_KEY, SESSION_STORAGE_KEY, STATE_STORAGE_KEY } from "../src/config";

type Listener = (changes: Record<string, { newValue: unknown }>, area: string) => void;

const store: Record<string, unknown> = {};
const listeners = new Set<Listener>();

/** Controls how the stubbed chrome.tabs.create behaves, so Sending / Failed /
 *  Sent are reached by pressing the real button, not by faking the state. */
let tabsMode: "ok" | "hang" | "fail" = "ok";

function put(patch: Record<string, unknown>) {
  const changes: Record<string, { newValue: unknown }> = {};
  for (const [k, v] of Object.entries(patch)) {
    store[k] = v;
    changes[k] = { newValue: v };
  }
  listeners.forEach((l) => l(changes, "local"));
}

const chromeStub = {
  storage: {
    local: {
      get: async (keys: string[] | string) => {
        const list = Array.isArray(keys) ? keys : [keys];
        return Object.fromEntries(list.map((k) => [k, store[k]]));
      },
      set: async (patch: Record<string, unknown>) => put(patch),
    },
    onChanged: {
      addListener: (l: Listener) => listeners.add(l),
      removeListener: (l: Listener) => listeners.delete(l),
    },
  },
  runtime: {
    sendMessage: async (msg: { type: string; id?: string; title?: string }) => {
      const s = store[STATE_STORAGE_KEY] as RecorderState;
      if (msg.type === "TEACHONCE_STOP") put({ [STATE_STORAGE_KEY]: { ...s, status: "idle" } });
      if (msg.type === "TEACHONCE_RENAME_PHASE")
        put({
          [STATE_STORAGE_KEY]: {
            ...s,
            phases: s.phases.map((p) => (p.id === msg.id ? { ...p, title: msg.title! } : p)),
          },
        });
      if (msg.type === "TEACHONCE_RERECORD")
        put({ [STATE_STORAGE_KEY]: { ...s, status: "countdown", countdownValue: 3 } });
      if (msg.type === "TEACHONCE_CANCEL_RERECORD")
        put({ [STATE_STORAGE_KEY]: { ...s, status: "recording", countdownValue: 0 } });
      return { ok: true };
    },
  },
  tabs: {
    create: async () => {
      if (tabsMode === "fail") throw new Error("The dashboard tab could not be opened.");
      if (tabsMode === "hang") await new Promise(() => {});
    },
  },
  downloads: {
    download: async () => 1,
  },
};

(globalThis as unknown as { chrome: unknown }).chrome = chromeStub;

const phase = (i: number, title: string, captures: number, ms: number): LivePhase => ({
  id: `p${i}`,
  index: i,
  title,
  captureCount: captures,
  durationMs: ms,
  thumbs: [],
});

const AUTO: LivePhase[] = [
  phase(1, "Open the first screen", 1, 18_000),
  phase(2, "Phase 2", 2, 42_000),
  phase(3, "Phase 3", 0, 11_000),
];

const NAMED: LivePhase[] = [
  { ...phase(1, "Open member list", 1, 18_000), redacted: true },
  phase(2, "Fill the invite form", 2, 42_000),
  phase(3, "Send the invitation", 1, 11_000),
];

const base = (phases: LivePhase[]): RecorderState => ({
  status: "idle",
  eventCount: 412,
  phaseCount: phases.length,
  captureCount: phases.reduce((a, p) => a + p.captureCount, 0),
  startedAt: Date.now() - 71_000,
  countdownValue: 0,
  countdownLabel: "",
  phases,
  activePhaseId: phases[phases.length - 1]?.id ?? null,
  workflowName: "Add a new team member",
});

const SCENES: Record<string, () => void> = {
  Start: () => {
    tabsMode = "ok";
    put({
      [STATE_STORAGE_KEY]: base([]),
      [SESSION_STORAGE_KEY]: undefined,
      [ENABLED_STORAGE_KEY]: true,
    });
  },
  Recording: () => {
    tabsMode = "ok";
    put({
      [STATE_STORAGE_KEY]: { ...base(AUTO), status: "recording" },
      [SESSION_STORAGE_KEY]: undefined,
    });
  },
  Reviewing: () => {
    tabsMode = "ok";
    put({ [STATE_STORAGE_KEY]: base(AUTO), [SESSION_STORAGE_KEY]: { id: "s1" } });
  },
  Ready: () => {
    tabsMode = "ok";
    put({ [STATE_STORAGE_KEY]: base(NAMED), [SESSION_STORAGE_KEY]: { id: "s1" } });
  },
  "Re-recording": () => {
    tabsMode = "ok";
    put({
      [STATE_STORAGE_KEY]: {
        ...base(NAMED),
        status: "countdown",
        countdownValue: 3,
        activePhaseId: "p2",
      },
      [SESSION_STORAGE_KEY]: undefined,
    });
  },
  "Sending (then press Send)": () => {
    tabsMode = "hang";
    put({ [STATE_STORAGE_KEY]: base(NAMED), [SESSION_STORAGE_KEY]: { id: "s1" } });
  },
  "Failed (then press Send)": () => {
    tabsMode = "fail";
    put({ [STATE_STORAGE_KEY]: base(NAMED), [SESSION_STORAGE_KEY]: { id: "s1" } });
  },
  "Sent (then press Send)": () => {
    tabsMode = "ok";
    put({ [STATE_STORAGE_KEY]: base(NAMED), [SESSION_STORAGE_KEY]: { id: "s1" } });
  },
};

SCENES.Ready();

const bar = document.getElementById("scenes")!;
for (const name of Object.keys(SCENES)) {
  const b = document.createElement("button");
  b.textContent = name;
  b.onclick = () => {
    // Remount so the panel's own send lifecycle resets with the scene.
    SCENES[name]();
    root.render(<Frame key={String(Date.now())} />);
  };
  bar.appendChild(b);
}

/* Imported after the stub is installed. */
const { SidePanel } = await import("../src/sidepanel/SidePanel");
await import("../src/sidepanel/sidepanel.css");

function Frame() {
  return <SidePanel />;
}

const root = createRoot(document.getElementById("panel")!);
root.render(
  <StrictMode>
    <Frame />
  </StrictMode>,
);
