import type { RecordedSession, SendState } from "@teachonce/shared";

import {
  describeUploadFailure,
  errorMessage,
  hasApprovedReview,
  type UploadResult,
} from "./upload";

export type { SendState };

export const IDLE_SEND_STATE: SendState = { phase: "idle" };

export interface SendFlowDeps {
  expectedSessionId: string;
  getCleanedSession: () => Promise<RecordedSession | undefined>;
  clearSessionsAfterUpload: (uploadedSessionId: string) => Promise<void>;
  saveState: (state: SendState) => Promise<void>;
  upload: (session: RecordedSession) => Promise<UploadResult>;
  openTab: (url: string) => Promise<void>;
  dashboardUrl: string;
  now?: () => number;
}

/**
 * Orchestrates sending a reviewed, cleaned recording:
 * 1. Read the cleaned session from its own storage key.
 * 2. Verify `cleaned.id === expectedSessionId` (refuse mismatch).
 * 3. Verify `cleaned.review?.approved === true` (refuse unapproved).
 * 4. Persist `sending` state with `sessionId`.
 * 5. Upload to the back end.
 * 6. On success: delete raw & cleaned sessions, open the workflow library with
 *    `?recording=<recordingId>` (plus `&draft=<draftId>` when the back end
 *    already made one), and persist `sent`.
 * 7. On failure: do NOT download automatically; persist `failed` with reason
 *    and keep raw & cleaned recordings available for retry or manual download.
 */
export async function runSendFlow(deps: SendFlowDeps): Promise<SendState> {
  const now = deps.now ?? Date.now;
  let session: RecordedSession | undefined;
  try {
    session = await deps.getCleanedSession();
  } catch (e) {
    const failed: SendState = {
      phase: "failed",
      sessionId: deps.expectedSessionId,
      error: `Could not read the cleaned recording: ${errorMessage(e)}`,
    };
    await deps.saveState(failed);
    return failed;
  }

  if (!session) {
    const failed: SendState = {
      phase: "failed",
      sessionId: deps.expectedSessionId,
      error: "No cleaned recording found in the browser. Review and try again.",
    };
    await deps.saveState(failed);
    return failed;
  }

  if (!deps.expectedSessionId || session.id !== deps.expectedSessionId) {
    const failed: SendState = {
      phase: "failed",
      sessionId: deps.expectedSessionId,
      reason: "session_mismatch",
      error: describeUploadFailure("session_mismatch"),
    };
    await deps.saveState(failed);
    return failed;
  }

  if (!hasApprovedReview(session)) {
    const failed: SendState = {
      phase: "failed",
      sessionId: session.id,
      reason: "not_reviewed",
      error:
        "This recording has not been reviewed and approved yet. Review and click Send before uploading.",
    };
    await deps.saveState(failed);
    return failed;
  }

  await deps.saveState({
    phase: "sending",
    sessionId: session.id,
    startedAt: now(),
  });

  let uploaded: UploadResult;
  try {
    uploaded = await deps.upload(session);
  } catch (e) {
    uploaded = {
      ok: false,
      reason: "network",
      error: errorMessage(e),
    };
  }

  if (uploaded.ok) {
    const handoffUrl = `${deps.dashboardUrl.replace(/\/+$/, "")}/library?recording=${encodeURIComponent(uploaded.recordingId)}${
      uploaded.draftId ? `&draft=${encodeURIComponent(uploaded.draftId)}` : ""
    }`;
    try {
      await deps.clearSessionsAfterUpload(session.id);
    } catch {
      // Upload already succeeded; keep the confirmed state.
    }
    try {
      await deps.openTab(handoffUrl);
    } catch {
      // Upload already succeeded; keep the confirmed state even if opening the tab fails.
    }
    const sent: SendState = {
      phase: "sent",
      sessionId: session.id,
      handoffUrl,
      outcome: { kind: "uploaded", recordingId: uploaded.recordingId },
    };
    await deps.saveState(sent);
    return sent;
  }

  const failureText = describeUploadFailure(uploaded.reason, uploaded.status);
  if (uploaded.error) {
    console.warn("[TeachOnce] Upload detail:", uploaded.error);
  }
  const failed: SendState = {
    phase: "failed",
    sessionId: session.id,
    reason: uploaded.reason,
    ...(uploaded.status !== undefined ? { status: uploaded.status } : {}),
    error: failureText,
  };
  await deps.saveState(failed);
  return failed;
}
