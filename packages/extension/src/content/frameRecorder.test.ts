import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const rr = vi.hoisted(() => ({ emit: null as null | ((e: unknown) => void) }));
vi.mock("rrweb", () => ({
  record: (opts: { emit: (e: unknown) => void }) => {
    rr.emit = opts.emit;
    return () => undefined;
  },
}));

import { FrameRecorder } from "./frameRecorder";

type Msg = { type: string; seq?: number; events?: unknown[]; recordingId?: string };
type Listener = (e: unknown) => void;

let listeners: Record<string, Listener[]>;
let runtimeListener: ((m: unknown, s: unknown, send: (r?: unknown) => void) => boolean) | null;
let sent: Msg[];
let respond: (m: Msg) => Promise<unknown>;
let recorder: FrameRecorder;

const ACK = { accepted: true, status: "ok" };
const ev = (id: number) => ({ type: 3, data: { source: 1, id } });
const batches = () => sent.filter((m) => m.type === "TEACHONCE_STREAM_BATCH");
const seqs = () => batches().map((m) => m.seq);
const fire = (name: string, e: unknown = {}) => listeners[name]?.forEach((l) => l(e));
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
  respond = async () => ACK;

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
          return Promise.resolve({ active: true, recordingId: "r1", startedAt: 1 });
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
    rr.emit!(ev(1));
    await advance(500); // batch 0 goes out and never answers
    expect(seqs()).toEqual([0]);

    rr.emit!(ev(2)); // arrives while batch 0 is in flight
    fire("pagehide");

    expect(seqs()).toEqual([0, 0, 1]);
    expect(batches()[1].events).toEqual([ev(1)]);
    expect(batches()[2].events).toEqual([ev(2)]);
  });

  it("(b) after a bfcache restore the next events use the next sequence number, nothing is sent twice", async () => {
    const d0 = deferred();
    respond = (m) => (m.seq === 0 && seqs().length === 1 ? d0.promise : Promise.resolve({ status: "duplicate" }));
    rr.emit!(ev(1));
    await advance(500);
    rr.emit!(ev(2));
    fire("pagehide"); // sends batch 0 again and batch 1
    fire("pageshow", { persisted: true });
    d0.resolve({ status: "duplicate" });
    await advance(2000); // queue drains: batch 1 is flushed and acknowledged

    const before = batches().length;
    rr.emit!(ev(3));
    await advance(5000);

    const after = batches().slice(before);
    expect(after.map((m) => m.seq)).toEqual([2]);
    expect(after[0].events).toEqual([ev(3)]);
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
