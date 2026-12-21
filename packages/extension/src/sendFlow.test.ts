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
  privacy: {
    maskAllInputs: true,
    maskTextClass: "rr-mask",
    blockClass: "rr-block",
    ignoreClass: "rr-ignore",
    collectFonts: false,
  },
};

describe("runSendFlow", () => {
  it("upload ok: opens dashboard and saves uploaded outcome without downloading", async () => {
    const states: SendState[] = [];
    const download = vi.fn(async () => undefined);
    const openTab = vi.fn(async () => undefined);

    const result = await runSendFlow({
      getSession: async () => sampleSession,
      saveState: async (s) => {
        states.push(s);
      },
      upload: async () => ({ ok: true, recordingId: "rec-7" }),
      download,
      openTab,
      dashboardUrl: "http://localhost:5173/",
      now: () => 1234,
    });

    expect(download).not.toHaveBeenCalled();
    expect(openTab).toHaveBeenCalledWith(
      "http://localhost:5173/library?handoff=sess-99",
    );
    expect(states[0]).toEqual({
      phase: "sending",
      sessionId: "sess-99",
      startedAt: 1234,
    });
    expect(result).toEqual({
      phase: "sent",
      sessionId: "sess-99",
      handoffUrl: "http://localhost:5173/library?handoff=sess-99",
      outcome: { kind: "uploaded", recordingId: "rec-7" },
    });
    expect(states[1]).toEqual(result);
  });

  it("upload fails and download ok: saves fallback outcome with reason and opens dashboard", async () => {
    const states: SendState[] = [];
    const download = vi.fn(async () => undefined);
    const openTab = vi.fn(async () => undefined);

    const result = await runSendFlow({
      getSession: async () => sampleSession,
      saveState: async (s) => {
        states.push(s);
      },
      upload: async () => ({
        ok: false,
        reason: "http",
        status: 503,
        error: "Unexpected HTTP status 503.",
      }),
      download,
      openTab,
      dashboardUrl: "http://localhost:5173",
      now: () => 1234,
    });

    expect(download).toHaveBeenCalledWith(
      sampleSession,
      "teachonce-session-sess-99.json",
    );
    expect(openTab).toHaveBeenCalledWith(
      "http://localhost:5173/library?handoff=sess-99",
    );
    expect(result).toEqual({
      phase: "sent",
      sessionId: "sess-99",
      handoffUrl: "http://localhost:5173/library?handoff=sess-99",
      outcome: {
        kind: "fallback",
        filename: "teachonce-session-sess-99.json",
        reason: "http",
        status: 503,
      },
    });
    expect(states[1]).toEqual(result);
  });

  it("both upload and download fail: saves failed state and does not claim file was saved", async () => {
    const states: SendState[] = [];
    const openTab = vi.fn(async () => undefined);

    const result = await runSendFlow({
      getSession: async () => sampleSession,
      saveState: async (s) => {
        states.push(s);
      },
      upload: async () => ({
        ok: false,
        reason: "timeout",
        error: "Upload timed out after 15000ms.",
      }),
      download: async () => {
        throw new Error("Download was interrupted.");
      },
      openTab,
      dashboardUrl: "http://localhost:5173",
      now: () => 1234,
    });

    expect(openTab).not.toHaveBeenCalled();
    expect(result.phase).toBe("failed");
    if (result.phase === "failed") {
      expect(result.reason).toBe("timeout");
      expect(result.downloadFailed).toBe(true);
      expect(result.downloadError).toBe("Download was interrupted.");
      expect(result.error).toMatch(/timed out/i);
      expect(result.error).toMatch(/still in the browser/i);
      expect(result.error).not.toMatch(/saved as a file/i);
    }
    expect(states[1]).toEqual(result);
  });

  it("fails cleanly when no session is in storage", async () => {
    const states: SendState[] = [];
    const result = await runSendFlow({
      getSession: async () => undefined,
      saveState: async (s) => {
        states.push(s);
      },
      upload: async () => ({ ok: true, recordingId: "unused" }),
      download: async () => undefined,
      openTab: async () => undefined,
      dashboardUrl: "http://localhost:5173",
    });

    expect(result.phase).toBe("failed");
    expect(states).toEqual([result]);
  });
});
