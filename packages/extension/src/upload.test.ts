import { afterEach, describe, expect, it, vi } from "vitest";
import type { RecordedSession } from "@teachonce/shared";

import {
  SEND_FAILURE_MESSAGE,
  SEND_UNCONFIRMED_MESSAGE,
  UPLOAD_TIMEOUT_MS,
  describeUploadFailure,
  uploadRecording,
} from "./upload";

const sampleSession: RecordedSession = {
  id: "sess-1",
  version: "1.0",
  workflowName: "Invoice import",
  href: "https://example.com",
  startedAt: 1_700_000_000_000,
  endedAt: 1_700_000_005_000,
  events: [{ type: 2, timestamp: 1_700_000_000_000 }],
  phases: [{ id: "p-1", at: 1_700_000_000_000, title: "Open inbox" }],
  captures: [],
  review: {
    approved: true,
    allowedForAI: true,
    reviewedAt: 1_700_000_010_000,
  },
  privacy: {
    maskAllInputs: true,
    maskTextClass: "rr-mask",
    blockClass: "rr-block",
    ignoreClass: "rr-ignore",
    collectFonts: false,
  },
};

afterEach(() => {
  vi.useRealTimers();
});

describe("uploadRecording", () => {
  it("returns ok with recordingId on HTTP 201", async () => {
    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ recordingId: "rec-42" }), {
        status: 201,
        headers: { "content-type": "application/json" },
      }),
    );

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000/",
      session: sampleSession,
      fetchFn,
    });

    expect(result).toEqual({ ok: true, recordingId: "rec-42" });
    expect(fetchFn).toHaveBeenCalledTimes(1);
    const [url, init] = fetchFn.mock.calls[0];
    expect(url).toBe("http://localhost:8000/api/v1/recordings");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({ "content-type": "application/json" });
    expect(init?.body).toBe(JSON.stringify(sampleSession));
  });

  it("returns http error when status is not 201", async () => {
    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response("Internal Server Error", { status: 500 }),
    );

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    expect(result).toMatchObject({ ok: false, reason: "http", status: 500 });
  });

  it("returns network error when fetch rejects", async () => {
    const fetchFn = vi
      .fn<typeof fetch>()
      .mockRejectedValue(new TypeError("Failed to fetch"));

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    expect(result).toEqual({
      ok: false,
      reason: "network",
      error: "Failed to fetch",
    });
  });

  it("returns timeout error when request exceeds timeout", async () => {
    vi.useFakeTimers();
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(
      (_url, init) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("The operation was aborted.", "AbortError"));
          });
        }),
    );

    const promise = uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    await vi.advanceTimersByTimeAsync(UPLOAD_TIMEOUT_MS);
    const result = await promise;

    expect(result).toEqual({
      ok: false,
      reason: "timeout",
      error: `Upload timed out after ${UPLOAD_TIMEOUT_MS}ms.`,
    });
  });

  it("returns http error on HTTP 200 (only 201 is accepted)", async () => {
    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ recordingId: "rec-42" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    expect(result).toMatchObject({ ok: false, reason: "http", status: 200 });
  });

  it("returns invalid_response on malformed 201 body", async () => {
    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response("{ not json", {
        status: 201,
        headers: { "content-type": "application/json" },
      }),
    );

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    expect(result).toMatchObject({
      ok: false,
      reason: "invalid_response",
      status: 201,
    });
  });

  it("returns invalid_response when 201 JSON is missing recordingId", async () => {
    const fetchFn = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ id: "rec-42" }), {
        status: 201,
        headers: { "content-type": "application/json" },
      }),
    );

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    expect(result).toMatchObject({
      ok: false,
      reason: "invalid_response",
      status: 201,
    });
  });

  it("returns timeout when aborted while reading the response body", async () => {
    vi.useFakeTimers();
    const fetchFn = vi.fn<typeof fetch>().mockImplementation(async (_url, init) => {
      return {
        status: 201,
        json: () =>
          new Promise((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => {
              reject(new DOMException("The operation was aborted.", "AbortError"));
            });
          }),
      } as Response;
    });

    const promise = uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    await vi.advanceTimersByTimeAsync(UPLOAD_TIMEOUT_MS);
    const result = await promise;

    expect(result).toEqual({
      ok: false,
      reason: "timeout",
      error: `Upload timed out after ${UPLOAD_TIMEOUT_MS}ms.`,
    });
  });

  it("handles non-Error rejections from fetch", async () => {
    const fetchFn = vi.fn<typeof fetch>().mockRejectedValue("socket hang up");

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000",
      session: sampleSession,
      fetchFn,
    });

    expect(result).toEqual({
      ok: false,
      reason: "network",
      error: "socket hang up",
    });
  });

  it("refuses to upload without review.approved === true and does not call fetch", async () => {
    const fetchFn = vi.fn<typeof fetch>();
    const unreviewed: RecordedSession = { ...sampleSession };
    delete unreviewed.review;

    const result = await uploadRecording({
      backendUrl: "http://localhost:8000",
      session: unreviewed,
      fetchFn,
    });

    expect(fetchFn).not.toHaveBeenCalled();
    expect(result).toMatchObject({
      ok: false,
      reason: "not_reviewed",
    });
  });

  it("uses unconfirmed wording for timeout/network/invalid_response and refused wording for http", () => {
    expect(describeUploadFailure("timeout")).toBe(SEND_UNCONFIRMED_MESSAGE);
    expect(describeUploadFailure("network")).toBe(SEND_UNCONFIRMED_MESSAGE);
    expect(describeUploadFailure("invalid_response", 201)).toBe(SEND_UNCONFIRMED_MESSAGE);
    expect(describeUploadFailure("http", 503)).toBe(SEND_FAILURE_MESSAGE);
  });
});
