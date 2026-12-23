import { beforeEach, describe, expect, it, vi } from "vitest";

import { ACTIVE_LAYER_SESSION_KEY, STATE_STORAGE_KEY } from "../config";
import {
  isReviewLayerActiveForSession,
  openReviewLayer,
  type ActiveLayerRecord,
} from "./controller";

function installChromeMock(opts?: {
  local?: Record<string, unknown>;
  session?: Record<string, unknown>;
  activeTab?: { id: number; url: string };
  tabsGet?: (id: number) => Promise<unknown>;
  executeScript?: (...args: unknown[]) => Promise<Array<{ result: unknown }>>;
}) {
  const localStore: Record<string, unknown> = { ...(opts?.local ?? {}) };
  const sessionStore: Record<string, unknown> = { ...(opts?.session ?? {}) };
  const activeTab = opts?.activeTab ?? { id: 10, url: "https://example.com" };

  const executeScript = vi.fn(
    opts?.executeScript ?? (async () => [{ result: true }]),
  );
  const tabsGet = vi.fn(opts?.tabsGet ?? (async (id: number) => ({ id })));
  const tabsQuery = vi.fn(async () => [activeTab]);
  const tabsCreate = vi.fn(async () => ({ id: 99 }));
  const tabsRemove = vi.fn(async () => undefined);

  vi.stubGlobal("chrome", {
    runtime: {
      getURL: vi.fn((p: string) => `chrome-extension://ext/${p}`),
    },
    storage: {
      local: {
        get: vi.fn(async (key?: string | string[] | null) => {
          if (!key) return { ...localStore };
          const keys = Array.isArray(key) ? key : [key];
          const out: Record<string, unknown> = {};
          for (const k of keys) if (k in localStore) out[k] = localStore[k];
          return out;
        }),
        set: vi.fn(async (items: Record<string, unknown>) => {
          Object.assign(localStore, items);
        }),
        remove: vi.fn(async (key: string | string[]) => {
          for (const k of Array.isArray(key) ? key : [key]) delete localStore[k];
        }),
      },
      session: {
        get: vi.fn(async (key?: string | string[] | null) => {
          if (!key) return { ...sessionStore };
          const keys = Array.isArray(key) ? key : [key];
          const out: Record<string, unknown> = {};
          for (const k of keys) if (k in sessionStore) out[k] = sessionStore[k];
          return out;
        }),
        set: vi.fn(async (items: Record<string, unknown>) => {
          Object.assign(sessionStore, items);
        }),
        remove: vi.fn(async (key: string | string[]) => {
          for (const k of Array.isArray(key) ? key : [key]) delete sessionStore[k];
        }),
      },
    },
    tabs: {
      get: tabsGet,
      query: tabsQuery,
      create: tabsCreate,
      remove: tabsRemove,
    },
    scripting: {
      executeScript,
    },
  });

  return { localStore, sessionStore, executeScript, tabsGet, tabsCreate, tabsRemove };
}

describe("review layer controller", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("isReviewLayerActiveForSession returns true when active and clears stale tab/iframe records", async () => {
    const active: ActiveLayerRecord = {
      sessionId: "s1",
      captureId: "c1",
      mode: "iframe",
      tabId: 10,
    };

    const ok = installChromeMock({ session: { [ACTIVE_LAYER_SESSION_KEY]: active } });
    expect(await isReviewLayerActiveForSession("s1")).toBe(true);
    expect(await isReviewLayerActiveForSession("other-session")).toBe(false);
    expect(ok.sessionStore[ACTIVE_LAYER_SESSION_KEY]).toBeDefined();

    // Closed tab clears stale record and does not block send.
    const closed = installChromeMock({
      session: { [ACTIVE_LAYER_SESSION_KEY]: active },
      tabsGet: async () => {
        throw new Error("No tab with id");
      },
    });
    expect(await isReviewLayerActiveForSession("s1")).toBe(false);
    expect(closed.sessionStore[ACTIVE_LAYER_SESSION_KEY]).toBeUndefined();

    // Existing tab where iframe is no longer in DOM clears stale record.
    const missingIframe = installChromeMock({
      session: { [ACTIVE_LAYER_SESSION_KEY]: active },
      executeScript: async () => [{ result: false }],
    });
    expect(await isReviewLayerActiveForSession("s1")).toBe(false);
    expect(missingIframe.sessionStore[ACTIVE_LAYER_SESSION_KEY]).toBeUndefined();
  });

  it("openReviewLayer refuses when recording status is not idle", async () => {
    const env = installChromeMock({
      local: { [STATE_STORAGE_KEY]: { status: "recording" } },
    });
    await expect(openReviewLayer("s1", "c1")).rejects.toThrow(/while recording/i);
    expect(env.executeScript).not.toHaveBeenCalled();
    expect(env.tabsCreate).not.toHaveBeenCalled();
  });

  it("openReviewLayer re-checks idle after inject and removes layer if recording started", async () => {
    let calls = 0;
    const env = installChromeMock({
      local: { [STATE_STORAGE_KEY]: { status: "idle" } },
      executeScript: async () => {
        calls += 1;
        // On inject call (2nd call after initial cleanup removeLayerFromTab), simulate recording starting.
        if (calls === 2) {
          env.localStore[STATE_STORAGE_KEY] = { status: "recording" };
          return [{ result: true }];
        }
        return [{ result: true }];
      },
    });

    await expect(openReviewLayer("s1", "c1")).rejects.toThrow(/while recording/i);
    expect(env.sessionStore[ACTIVE_LAYER_SESSION_KEY]).toBeUndefined();
  });

  it("openReviewLayer guards against concurrent opens", async () => {
    const env = installChromeMock({
      local: { [STATE_STORAGE_KEY]: { status: "idle" } },
    });
    const [r1, r2] = await Promise.all([
      openReviewLayer("s1", "c1"),
      openReviewLayer("s1", "c2"),
    ]);
    expect(r1).toEqual(r2);
    expect(env.tabsCreate).not.toHaveBeenCalled();
    // Only 1 cleanup script + 1 inject script = 2 total calls instead of 4.
    expect(env.executeScript).toHaveBeenCalledTimes(2);
  });
});
