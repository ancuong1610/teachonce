import type { RecordedSession } from "@teachonce/shared";

import {
  describeUploadFailure,
  errorMessage,
  type UploadFailureReason,
  type UploadResult,
} from "./upload";

export type SendState =
  | { phase: "idle" }
  | { phase: "sending"; sessionId: string; startedAt: number }
  | {
      phase: "sent";
      sessionId: string;
      handoffUrl: string;
      outcome:
        | { kind: "uploaded"; recordingId: string }
        | {
            kind: "fallback";
            filename: string;
            reason: UploadFailureReason;
            status?: number;
          };
    }
  | {
      phase: "failed";
      sessionId?: string;
      reason?: UploadFailureReason;
      status?: number;
      error: string;
      downloadFailed?: boolean;
      downloadError?: string;
    };

export const IDLE_SEND_STATE: SendState = { phase: "idle" };

export interface SendFlowDeps {
  getSession: () => Promise<RecordedSession | undefined>;
  saveState: (state: SendState) => Promise<void>;
  upload: (session: RecordedSession) => Promise<UploadResult>;
  download: (session: RecordedSession, filename: string) => Promise<void>;
  openTab: (url: string) => Promise<void>;
  dashboardUrl: string;
  now?: () => number;
}

/**
 * Orchestrates sending the latest recorded session:
 * 1. Read the session from storage (never passed over extension messaging).
 * 2. Persist `sending` state so a reopened side panel reflects progress.
 * 3. Upload to the back end.
 * 4. On upload success, open the dashboard and persist `sent` (`uploaded`).
 * 5. On upload failure, attempt a fallback JSON download (Blob URL via offscreen).
 *    - If download completes, open the dashboard and persist `sent` (`fallback`)
 *      with the upload failure reason preserved.
 *    - If download fails, persist `failed` (do NOT claim it was saved as a file)
 *      with the upload failure reason and clear retryable messaging.
 */
export async function runSendFlow(deps: SendFlowDeps): Promise<SendState> {
  const now = deps.now ?? Date.now;
  let session: RecordedSession | undefined;
  try {
    session = await deps.getSession();
  } catch (e) {
    const failed: SendState = {
      phase: "failed",
      error: `Could not read the recorded session: ${errorMessage(e)}`,
    };
    await deps.saveState(failed);
    return failed;
  }

  if (!session) {
    const failed: SendState = {
      phase: "failed",
      error: "No recorded session found in the browser. Record a task first.",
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

  const handoffUrl = `${deps.dashboardUrl.replace(/\/+$/, "")}/library?handoff=${session.id}`;

  if (uploaded.ok) {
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

  const filename = `teachonce-session-${session.id}.json`;
  try {
    await deps.download(session, filename);
  } catch (e) {
    const failureText = describeUploadFailure(uploaded.reason, uploaded.status);
    const failed: SendState = {
      phase: "failed",
      sessionId: session.id,
      reason: uploaded.reason,
      ...(uploaded.status !== undefined ? { status: uploaded.status } : {}),
      downloadFailed: true,
      downloadError: errorMessage(e),
      error: `${failureText} The fallback download also failed. Your recording is still in the browser and can be sent again.`,
    };
    await deps.saveState(failed);
    return failed;
  }

  try {
    await deps.openTab(handoffUrl);
  } catch {
    // Download already completed; keep the saved-as-file state.
  }

  const sent: SendState = {
    phase: "sent",
    sessionId: session.id,
    handoffUrl,
    outcome: {
      kind: "fallback",
      filename,
      reason: uploaded.reason,
      ...(uploaded.status !== undefined ? { status: uploaded.status } : {}),
    },
  };
  await deps.saveState(sent);
  return sent;
}
