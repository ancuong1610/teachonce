import { afterEach, describe, expect, it, vi } from "vitest";

import { removedCapturesStorageKey } from "../config";
import {
  filterRemovedCaptureEvents,
  loadRemovedCaptureIds,
  saveRemovedCaptureIds,
} from "./removedCaptures";

function stubChromeStorage() {
  const store: Record<string, unknown> = {};
  vi.stubGlobal("chrome", {
    storage: {
      local: {
        get: vi.fn(async (key: string) => (key in store ? { [key]: store[key] } : {})),
        set: vi.fn(async (items: Record<string, unknown>) => {
          Object.assign(store, items);
        }),
        remove: vi.fn(async (key: string) => {
          delete store[key];
        }),
      },
    },
  });
  return store;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("removedCaptures persistence and event filtering", () => {
  it("persists removed capture ids per session so reload keeps them removed", async () => {
    const store = stubChromeStorage();

    await saveRemovedCaptureIds("session-a", new Set(["c1", "c3"]));
    await saveRemovedCaptureIds("session-b", new Set(["c2"]));

    expect(store[removedCapturesStorageKey("session-a")]).toEqual(["c1", "c3"]);
    expect(store[removedCapturesStorageKey("session-b")]).toEqual(["c2"]);

    // Simulate reload: load back from storage.
    const reloadedA = await loadRemovedCaptureIds("session-a");
    const reloadedB = await loadRemovedCaptureIds("session-b");
    expect([...reloadedA]).toEqual(["c1", "c3"]);
    expect([...reloadedB]).toEqual(["c2"]);

    // Saving an empty set removes the storage key.
    await saveRemovedCaptureIds("session-a", new Set());
    expect(store[removedCapturesStorageKey("session-a")]).toBeUndefined();
    expect((await loadRemovedCaptureIds("session-a")).size).toBe(0);
  });

  it("drops teachonce-capture custom events of removed captures while keeping others", () => {
    const events = [
      { type: 5, timestamp: 1, data: { tag: "teachonce-phase-cut", payload: { id: "p1", title: "Step 1" } } },
      { type: 5, timestamp: 2, data: { tag: "teachonce-capture", payload: { id: "c1", phaseId: "p1" } } },
      { type: 5, timestamp: 3, data: { tag: "teachonce-capture", payload: { id: "c2", phaseId: "p1" } } },
      { type: 5, timestamp: 4, data: { tag: "other-event", payload: { id: "c1" } } },
    ];

    const filtered = filterRemovedCaptureEvents(events, new Set(["c1"]));
    expect(filtered).toEqual([events[0], events[2], events[3]]);

    // Empty removed set returns events untouched.
    expect(filterRemovedCaptureEvents(events, new Set())).toBe(events);
  });
});
