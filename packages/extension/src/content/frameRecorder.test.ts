import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const rr = vi.hoisted(() => ({
  emit: null as null | ((e: unknown) => void),
  stop: vi.fn(),
  takeFullSnapshot: vi.fn(),
}));
vi.mock("rrweb", () => {
  const record = Object.assign(
    (opts: { emit: (e: unknown) => void }) => {
      rr.emit = opts.emit;
      return rr.stop;
    },
    {
      takeFullSnapshot: (isCheckout?: boolean) => {
        rr.takeFullSnapshot(isCheckout);
        rr.emit?.({ type: 2, data: { checkout: Boolean(isCheckout) } });
      },
    },
  );
  return { record };
});

import {
  FrameRecorder,
  MAX_UNINTERACTED_EVENTS,
} from "./frameRecorder";

type Msg = {
  type: string;
  seq?: number;
  events?: unknown[];
  recordingId?: string;
  streamId?: string;
  interacted?: boolean;
  startedAt?: number;
};
type Listener = (e: unknown) => void;

let listeners: Record<string, Listener[]>;
let runtimeListener: ((m: unknown, s: unknown, send: (r?: unknown) => void) => boolean) | null;
let sent: Msg[];
let respond: (m: Msg) => Promise<unknown>;
let queryRespond: () => Promise<unknown>;
let recorder: FrameRecorder;

const ACK = { accepted: true, status: "ok" };
const ev = (id: number) => ({ type: 3, data: { source: 1, id } });
const batches = () => sent.filter((m) => m.type === "TEACHONCE_STREAM_BATCH");
const seqs = () => batches().map((m) => m.seq);
const fire = (name: string, e: unknown = {}) => listeners[name]?.forEach((l) => l(e));
const interact = () => fire("input", { isTrusted: true, target: null });
const advance = (ms: number) => vi.advanceTimersByTimeAsync(ms);

function deferred() {
  let resolve!: (v: unknown) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<unknown>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(async () => {
  vi.useFakeTimers();
  listeners = {};
  runtimeListener = null;
  sent = [];
  rr.emit = null;
  rr.stop = vi.fn();
  rr.takeFullSnapshot = vi.fn();
  respond = async () => ACK;
  queryRespond = async () => ({ active: true, recordingId: "r1", startedAt: 1 });

  const win: Record<string, unknown> = {
    addEventListener: (n: string, l: Listener) => (listeners[n] ??= []).push(l),
    removeEventListener: (n: string, l: Listener) => {
      listeners[n] = (listeners[n] ?? []).filter((x) => x !== l);
    },
    setTimeout: (...a: Parameters<typeof setTimeout>) => globalThis.setTimeout(...a),
    clearTimeout: (id: number) => globalThis.clearTimeout(id),
    location: { origin: "http://example.test" },
  };
  win.top = win;
  vi.stubGlobal("window", win);
  vi.stubGlobal("Node", class {});
  vi.stubGlobal("document", { getElementById: () => null });
  vi.stubGlobal("chrome", {
    runtime: {
      onMessage: {
        addListener: (l: typeof runtimeListener) => (runtimeListener = l),
        removeListener: () => (runtimeListener = null),
      },
      sendMessage: (m: Msg) => {
        sent.push(m);
        if (m.type === "TEACHONCE_QUERY_RECORDING") {
          return queryRespond();
        }
        return respond(m);
      },
    },
  });

  recorder = new FrameRecorder();
  recorder.start();
  await advance(0);
  expect(rr.emit).not.toBeNull();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("FrameRecorder batching", () => {
  it("(a) pagehide resends the in-flight batch and sends newer events as the next batch", async () => {
    respond = (m) => (m.seq === 0 && seqs().length === 1 ? new Promise(() => undefined) : Promise.resolve(ACK));
    interact();
    rr.emit!(ev(1));
    await advance(500); // batch 0 goes out and never answers
    expect(seqs()).toEqual([0]);

    rr.emit!(ev(2)); // arrives while batch 0 is in flight
    fire("pagehide");

    expect(seqs()).toEqual([0, 0, 1]);
    expect(batches()[1].events).toEqual([ev(1)]);
    expect(batches()[2].events).toEqual([ev(2)]);
  });

  it("(b) after a bfcache restore while recording is active, a new stream starts with seq 0 and a new streamId", async () => {
    interact();
    rr.emit!(ev(1));
    await advance(500);
    const firstStreamId = batches()[0].streamId;
    const firstStartedAt = batches()[0].startedAt;
    expect(firstStreamId).toBeTruthy();

    await advance(50);
    fire("pageshow", { persisted: true });
    await advance(0);
    expect(rr.stop).toHaveBeenCalledTimes(1);

    // Untouched after restore until a trusted interaction happens.
    rr.emit!(ev(2));
    await advance(1000);
    expect(batches()).toHaveLength(1);

    interact();
    await advance(500);
    expect(batches()).toHaveLength(2);
    expect(batches()[1].streamId).not.toBe(firstStreamId);
    expect(batches()[1].startedAt).toBeGreaterThan(firstStartedAt!);
    expect(batches()[1].seq).toBe(0);
    expect(batches()[1].events).toEqual([ev(2)]);
  });

  it("(c) a rejected send is retried with the same sequence number and loses nothing", async () => {
    let first = true;
    respond = async () => {
      if (first) {
        first = false;
        throw new Error("receiving end does not exist");
      }
      return ACK;
    };
    interact();
    rr.emit!(ev(1));
    await advance(500);
    await advance(300); // retry timer
    rr.emit!(ev(2));
    await advance(1000);

    expect(seqs()).toEqual([0, 0, 1]);
    expect(batches()[0].events).toEqual([ev(1)]);
    expect(batches()[1].events).toEqual([ev(1)]);
    expect(batches()[2].events).toEqual([ev(2)]);
  });

  it("(d) stop answers only after the last batch is acknowledged", async () => {
    const d0 = deferred();
    const d1 = deferred();
    respond = (m) => (m.seq === 0 ? d0.promise : d1.promise);
    interact();
    rr.emit!(ev(1));
    await advance(500); // batch 0 in flight
    rr.emit!(ev(2)); // still in the buffer

    const sendResponse = vi.fn();
    expect(runtimeListener).not.toBeNull();
    const async_ = runtimeListener!({ type: "TEACHONCE_RECORDING_STOPPED", recordingId: "r1" }, {}, sendResponse);
    expect(async_).toBe(true);

    await advance(100);
    expect(sendResponse).not.toHaveBeenCalled();
    d0.resolve(ACK);
    await advance(100);
    expect(seqs()).toEqual([0, 1]); // batch 1 sent, not yet acknowledged
    expect(sendResponse).not.toHaveBeenCalled();
    d1.resolve(ACK);
    await advance(100);
    expect(sendResponse).toHaveBeenCalledWith({ ok: true });
  });
});

describe("FrameRecorder audit fixes", () => {
  it("finding 2: untouched frame sends nothing until first trusted interaction, then flushes the buffer", async () => {
    rr.emit!(ev(1));
    rr.emit!(ev(2));
    await advance(5000);
    fire("pagehide");
    // Untrusted event must NOT trigger sending.
    fire("click", { isTrusted: false, target: null });
    await advance(5000);
    expect(batches()).toHaveLength(0);

    // First trusted interaction sends the buffered events.
    interact();
    await advance(500);
    expect(batches()).toHaveLength(1);
    expect(batches()[0].interacted).toBe(true);
    expect(batches()[0].events).toEqual([ev(1), ev(2)]);
  });

  it("finding 2: untouched frame replaces buffer with a fresh full snapshot checkout when event limit is exceeded", async () => {
    for (let i = 0; i <= MAX_UNINTERACTED_EVENTS; i += 1) {
      rr.emit!(ev(i));
    }
    expect(rr.takeFullSnapshot).toHaveBeenCalledWith(true);
    expect(batches()).toHaveLength(0);

    interact();
    await advance(500);
    expect(batches()).toHaveLength(1);
    expect(batches()[0].events).toEqual([{ type: 2, data: { checkout: true } }]);
  });

  it("finding 2: untouched frame sends nothing on stop", async () => {
    rr.emit!(ev(1));
    const sendResponse = vi.fn();
    runtimeListener!({ type: "TEACHONCE_RECORDING_STOPPED", recordingId: "r1" }, {}, sendResponse);
    await advance(100);
    expect(sendResponse).toHaveBeenCalledWith({ ok: true });
    expect(batches()).toHaveLength(0);
    expect(rr.stop).toHaveBeenCalledTimes(1);
  });

  it("finding 5: bfcache restore when recording is inactive tears rrweb down", async () => {
    queryRespond = async () => ({ active: false });
    fire("pageshow", { persisted: true });
    await advance(0);
    expect(rr.stop).toHaveBeenCalledTimes(1);

    // Subsequent interactions must not send anything.
    interact();
    rr.emit!(ev(99));
    await advance(1000);
    expect(batches()).toHaveLength(0);
  });

  it("finding 6: ignored batch ack stops rrweb, clears timers and recordingId", async () => {
    respond = async () => ({ accepted: false, status: "ignored" });
    interact();
    rr.emit!(ev(1));
    await advance(500);
    expect(rr.stop).toHaveBeenCalledTimes(1);
    expect(batches()).toHaveLength(1);

    // Further events or interactions must not send anything.
    interact();
    rr.emit!(ev(2));
    await advance(5000);
    expect(batches()).toHaveLength(1);
  });
});
