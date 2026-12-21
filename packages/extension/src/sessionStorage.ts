import type { SendState } from "@teachonce/shared";

import { SEND_UNCONFIRMED_MESSAGE, STALE_SENDING_MS } from "./upload";

/**
 * Turns a stuck `sending` state into `failed` with retry:
 * either on service worker startup (`force === true`) or when older than
 * `STALE_SENDING_MS` (upload timeout + 5 s).
 */
export function normalizeStaleSendingState(
  state: SendState | undefined,
  options: { now?: number; force?: boolean } = {},
): SendState | null {
  if (!state || state.phase !== "sending") return null;
  const now = options.now ?? Date.now();
  const isStale = options.force || now - state.startedAt > STALE_SENDING_MS;
  if (!isStale) return null;
  return {
    phase: "failed",
    sessionId: state.sessionId,
    reason: "timeout",
    error: SEND_UNCONFIRMED_MESSAGE,
  };
}
