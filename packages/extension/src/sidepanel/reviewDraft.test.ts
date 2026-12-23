import { beforeEach, describe, expect, it, vi } from "vitest";

import type { RecordedSession, RecordingStream } from "@teachonce/shared";
import { reviewDraftStorageKey } from "../config";

const { mockCleanMultiStream } = vi.hoisted(() => ({
  mockCleanMultiStream: vi.fn(
    async (
      session: RecordedSession,
      _streams: RecordingStream[],
      _meta: unknown,
      redactions: Record<string, unknown>,
      opts: { taskDescription?: string; removedLabels?: Iterable<string> },
    ) => ({
      ...session,
      _usedRedactions: redactions,
      _usedRemovedLabels: [...(opts.removedLabels ?? [])],
      review: {
        approved: true as const,
        allowedForAI: true as const,
        reviewedAt: 12345,
        ...(opts.taskDescription ? { taskDescription: opts.taskDescription } : {}),
      },
    }),
  ),
}));

vi.mock("@teachonce/shared", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@teachonce/shared")>();
  return {
    ...actual,
    cleanMultiStreamSessionInBrowser: mockCleanMultiStream,
  };
});

import {
  clearReviewDraft,
  loadReviewDraft,
  patchReviewDraft,
  saveCaptureRedactions,
} from "./reviewDraft";
import { prepareCleanedSessionForSend } from "./useReview";

function installMemoryStorage() {
  const store: Record<string, unknown> = {};
  vi.stubGlobal("chrome", {
    storage: {
      local: {
        get: vi.fn(async (key?: string | string[] | null) => {
          if (!key) return { ...store };
          const keys = Array.isArray(key) ? key : [key];
          const out: Record<string, unknown> = {};
          for (const k of keys) {
            if (k in store) out[k] = store[k];
          }
          return out;
        }),
        set: vi.fn(async (items: Record<string, unknown>) => {
          Object.assign(store, items);
        }),
        remove: vi.fn(async (key: string | string[]) => {
          for (const k of Array.isArray(key) ? key : [key]) delete store[k];
        }),
      },
    },
  });
  return store;
}

describe("reviewDraft persistence", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("persists name, note, redactions, and removed labels per session and clears cleanly", async () => {
    const store = installMemoryStorage();

    await patchReviewDraft("s1", {
      workflowName: "Send invoice",
      taskDescription: "Automate monthly invoices",
      removedLabels: ["Delete", "Delete", "Secret"],
    });
    await saveCaptureRedactions("s1", "c1", [
      { id: "r1", x: 0.1, y: 0.2, w: 0.3, h: 0.1 },
      { id: "r0", x: 0, y: 0, w: 0, h: 0.1 }, // zero-width dropped
    ]);

    const loaded = await loadReviewDraft("s1");
    expect(loaded).toEqual({
      workflowName: "Send invoice",
      taskDescription: "Automate monthly invoices",
      redactions: { c1: [{ id: "r1", x: 0.1, y: 0.2, w: 0.3, h: 0.1 }] },
      removedLabels: ["Delete", "Secret"],
    });

    await clearReviewDraft("s1");
    expect(store[reviewDraftStorageKey("s1")]).toBeUndefined();
    expect(await loadReviewDraft("s1")).toEqual({ redactions: {}, removedLabels: [] });
  });

  it("prepareCleanedSessionForSend always re-reads persisted redactions, name, note, and removed labels", async () => {
    installMemoryStorage();

    const session: RecordedSession = {
      id: "s-send",
      version: "1.0",
      workflowName: "Original name",
      href: "https://app.test",
      startedAt: 1000,
      endedAt: 5000,
      events: [],
      phases: [{ id: "p1", at: 1000, title: "Renamed step" }],
      captures: [{ id: "c1", at: 2000, phaseId: "p1", thumb: "data:image/jpeg;base64,AA" }],
      privacy: {
        maskAllInputs: true,
        maskTextClass: "rr-mask",
        blockClass: "rr-block",
        ignoreClass: "rr-ignore",
        collectFonts: false,
      },
    };

    // Simulate the layer saving a redaction directly to storage after the panel mounted.
    await saveCaptureRedactions("s-send", "c1", [
      { id: "layer-box", x: 0.25, y: 0.25, w: 0.5, h: 0.2 },
    ]);
    await patchReviewDraft("s-send", {
      workflowName: "Persisted name",
      taskDescription: "Persisted note",
      removedLabels: ["Private button"],
    });

    const result = await prepareCleanedSessionForSend({
      session,
      streams: [],
      captureMetaById: {},
      customEvents: [],
      fallbackWorkflowName: "Stale name",
      fallbackTaskDescription: "Stale note",
      fallbackRemovedLabels: [],
      fallbackRemovedCaptureIds: new Set(),
      reviewedAt: 99999,
    });

    expect(mockCleanMultiStream).toHaveBeenCalledTimes(1);
    const callArgs = mockCleanMultiStream.mock.calls[0];
    expect(callArgs[0].workflowName).toBe("Persisted name");
    expect(callArgs[0].phases[0].title).toBe("Renamed step");
    expect(callArgs[3]).toEqual({
      c1: [{ id: "layer-box", x: 0.25, y: 0.25, w: 0.5, h: 0.2 }],
    });
    expect(callArgs[4].taskDescription).toBe("Persisted note");
    expect(callArgs[4].removedLabels).toEqual(["Private button"]);
    expect(result.jsonBytes).toBeGreaterThan(0);
  });

  it("serializes concurrent draft writes without losing updates (fallback queue)", async () => {
    installMemoryStorage();
    const originalLocks = (navigator as { locks?: unknown }).locks;
    Object.defineProperty(navigator, "locks", { value: undefined, configurable: true });
    try {
      await Promise.all([
        saveCaptureRedactions("s-conc", "c1", [{ id: "r1", x: 0.1, y: 0.1, w: 0.2, h: 0.2 }]),
        saveCaptureRedactions("s-conc", "c2", [{ id: "r2", x: 0.2, y: 0.2, w: 0.2, h: 0.2 }]),
        patchReviewDraft("s-conc", { workflowName: "Concurrent" }),
        patchReviewDraft("s-conc", { taskDescription: "Note" }),
      ]);

      const loaded = await loadReviewDraft("s-conc");
      expect(loaded.workflowName).toBe("Concurrent");
      expect(loaded.taskDescription).toBe("Note");
      expect(loaded.redactions.c1).toHaveLength(1);
      expect(loaded.redactions.c2).toHaveLength(1);
    } finally {
      Object.defineProperty(navigator, "locks", { value: originalLocks, configurable: true });
    }
  });

  it("uses navigator.locks.request when available", async () => {
    installMemoryStorage();
    const request = vi.fn(async (_name: string, cb: () => Promise<unknown>) => cb());
    const originalLocks = (navigator as { locks?: unknown }).locks;
    Object.defineProperty(navigator, "locks", { value: { request }, configurable: true });
    try {
      await patchReviewDraft("s-lock", { workflowName: "Locked" });
      expect(request).toHaveBeenCalledTimes(1);
      expect(request.mock.calls[0][0]).toBe("teachonce:review-draft:s-lock");
    } finally {
      Object.defineProperty(navigator, "locks", { value: originalLocks, configurable: true });
    }
  });

  it("prepareCleanedSessionForSend uses the UNION of persisted and in-memory removed captures and labels", async () => {
    installMemoryStorage();
    const { saveRemovedCaptureIds } = await import("./removedCaptures");

    const session: RecordedSession = {
      id: "s-union",
      version: "1.0",
      workflowName: "Union test",
      href: "https://app.test",
      startedAt: 1000,
      endedAt: 5000,
      events: [],
      phases: [{ id: "p1", at: 1000, title: "Step 1" }],
      captures: [
        { id: "c1", at: 2000, phaseId: "p1", thumb: "data:image/jpeg;base64,AA" },
        { id: "c2", at: 2500, phaseId: "p1", thumb: "data:image/jpeg;base64,BB" },
        { id: "c3", at: 3000, phaseId: "p1", thumb: "data:image/jpeg;base64,CC" },
      ],
      privacy: {
        maskAllInputs: true,
        maskTextClass: "rr-mask",
        blockClass: "rr-block",
        ignoreClass: "rr-ignore",
        collectFonts: false,
      },
    };

    await saveRemovedCaptureIds("s-union", new Set(["c1"]));
    await patchReviewDraft("s-union", { removedLabels: ["Persisted label"] });

    await prepareCleanedSessionForSend({
      session,
      streams: [],
      captureMetaById: {},
      customEvents: [],
      fallbackWorkflowName: "Union test",
      fallbackTaskDescription: "",
      fallbackRemovedLabels: ["Memory label"],
      fallbackRemovedCaptureIds: new Set(["c2"]),
      reviewedAt: 99999,
    });

    const callArgs = mockCleanMultiStream.mock.calls[0];
    expect(callArgs[0].captures.map((c: { id: string }) => c.id)).toEqual(["c3"]);
    expect([...(callArgs[4].removedLabels ?? [])].sort()).toEqual([
      "Memory label",
      "Persisted label",
    ]);
  });
});
