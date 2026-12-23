import { describe, expect, it, vi } from "vitest";
import type { RecordedSession } from "@teachonce/shared";

import { runSendFlow, type SendState } from "./sendFlow";

const sampleSession: RecordedSession = {
  id: "sess-99",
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

describe("runSendFlow", () => {
  it("upload ok: clears sessions, opens dashboard with ?recording=<id>, and saves sent", async () => {
    const states: SendState[] = [];
    const clearSessionsAfterUpload = vi.fn(async () => undefined);
    const openTab = vi.fn(async () => undefined);

    const result = await runSendFlow({
      expectedSessionId: "sess-99",
      getCleanedSession: async () => sampleSession,
      clearSessionsAfterUpload,
      saveState: async (s) => {
        states.push(s);
      },
      upload: async () => ({ ok: true, recordingId: "rec-7" }),
      openTab,
      dashboardUrl: "http://localhost:5173/",
      now: () => 1234,
    });

    expect(clearSessionsAfterUpload).toHaveBeenCalledWith("sess-99");
    expect(openTab).toHaveBeenCalledWith(
      "http://localhost:5173/library?recording=rec-7",
    );
    expect(states[0]).toEqual({
      phase: "sending",
      sessionId: "sess-99",
      startedAt: 1234,
    });
    expect(result).toEqual({
      phase: "sent",
      sessionId: "sess-99",
      handoffUrl: "http://localhost:5173/library?recording=rec-7",
      outcome: { kind: "uploaded", recordingId: "rec-7" },
    });
    expect(states[1]).toEqual(result);
  });

  it("upload fails: does not clear sessions, does not open dashboard, saves failed state", async () => {
    const states: SendState[] = [];
    const clearSessionsAfterUpload = vi.fn(async () => undefined);
    const openTab = vi.fn(async () => undefined);

    const result = await runSendFlow({
      expectedSessionId: "sess-99",
      getCleanedSession: async () => sampleSession,
      clearSessionsAfterUpload,
      saveState: async (s) => {
        states.push(s);
      },
      upload: async () => ({
        ok: false,
        reason: "http",
        status: 503,
        error: "Unexpected HTTP status 503.",
      }),
      openTab,
      dashboardUrl: "http://localhost:5173",
      now: () => 1234,
    });

    expect(clearSessionsAfterUpload).not.toHaveBeenCalled();
    expect(openTab).not.toHaveBeenCalled();
    expect(result).toEqual({
      phase: "failed",
      sessionId: "sess-99",
      reason: "http",
      status: 503,
      error: "We could not send your recording. Nothing was sent. Please try again.",
    });
    expect(states[1]).toEqual(result);
  });

  it("adds the draft id to the library link when the back end returns one", async () => {
    const openTab = vi.fn(async () => undefined);
    await runSendFlow({
      expectedSessionId: "sess-99",
      getCleanedSession: async () => sampleSession,
      clearSessionsAfterUpload: async () => undefined,
      saveState: async () => undefined,
      upload: async () => ({ ok: true, recordingId: "rec-7", draftId: "d 1" }),
      openTab,
      dashboardUrl: "http://localhost:5173",
    });
    expect(openTab).toHaveBeenCalledWith("http://localhost:5173/library?recording=rec-7&draft=d%201");
  });

  it("refuses upload when expectedSessionId does not match cleaned session id", async () => {
    const states: SendState[] = [];
    const upload = vi.fn(async () => ({ ok: true as const, recordingId: "unused" }));
    const openTab = vi.fn(async () => undefined);
    const clearSessionsAfterUpload = vi.fn(async () => undefined);

    const result = await runSendFlow({
      expectedSessionId: "sess-OTHER",
      getCleanedSession: async () => sampleSession,
      clearSessionsAfterUpload,
      saveState: async (s) => {
        states.push(s);
      },
      upload,
      openTab,
      dashboardUrl: "http://localhost:5173",
    });

    expect(upload).not.toHaveBeenCalled();
    expect(clearSessionsAfterUpload).not.toHaveBeenCalled();
    expect(openTab).not.toHaveBeenCalled();
    expect(result).toMatchObject({
      phase: "failed",
      sessionId: "sess-OTHER",
      reason: "session_mismatch",
    });
    expect(states).toEqual([result]);
  });

  it("fails cleanly when no cleaned session is in storage", async () => {
    const states: SendState[] = [];
    const result = await runSendFlow({
      expectedSessionId: "sess-99",
      getCleanedSession: async () => undefined,
      clearSessionsAfterUpload: async () => undefined,
      saveState: async (s) => {
        states.push(s);
      },
      upload: async () => ({ ok: true, recordingId: "unused" }),
      openTab: async () => undefined,
      dashboardUrl: "http://localhost:5173",
    });

    expect(result.phase).toBe("failed");
    expect(states).toEqual([result]);
  });

  it("refuses to upload when review.approved !== true", async () => {
    const states: SendState[] = [];
    const upload = vi.fn(async () => ({ ok: true as const, recordingId: "unused" }));
    const openTab = vi.fn(async () => undefined);
    const unreviewed: RecordedSession = { ...sampleSession };
    delete unreviewed.review;

    const result = await runSendFlow({
      expectedSessionId: "sess-99",
      getCleanedSession: async () => unreviewed,
      clearSessionsAfterUpload: async () => undefined,
      saveState: async (s) => {
        states.push(s);
      },
      upload,
      openTab,
      dashboardUrl: "http://localhost:5173",
    });

    expect(upload).not.toHaveBeenCalled();
    expect(openTab).not.toHaveBeenCalled();
    expect(result).toMatchObject({
      phase: "failed",
      sessionId: "sess-99",
      reason: "not_reviewed",
    });
    expect(states).toEqual([result]);
  });
});
