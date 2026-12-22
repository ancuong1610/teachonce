import { describe, expect, it } from "vitest";
import type { SendState } from "@teachonce/shared";

import { normalizeStaleSendingState } from "./sessionStorage";
import { SEND_UNCONFIRMED_MESSAGE, STALE_SENDING_MS } from "./upload";

describe("sessionStorage helpers", () => {
  it("turns a stuck sending state into failed only when stale or forced", () => {
    const sending: SendState = {
      phase: "sending",
      sessionId: "rec-A",
      startedAt: 1000,
    };
    expect(normalizeStaleSendingState(sending, { now: 1000 + STALE_SENDING_MS - 1 })).toBeNull();
    expect(normalizeStaleSendingState(sending, { now: 1000 + STALE_SENDING_MS + 1 })).toMatchObject({
      phase: "failed",
      sessionId: "rec-A",
      reason: "timeout",
      error: SEND_UNCONFIRMED_MESSAGE,
    });
    expect(normalizeStaleSendingState(sending, { force: true })).toMatchObject({
      phase: "failed",
      sessionId: "rec-A",
      reason: "timeout",
      error: SEND_UNCONFIRMED_MESSAGE,
    });
  });
});
