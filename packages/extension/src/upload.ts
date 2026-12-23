import type { RecordedSession, UploadFailureReason } from "@teachonce/shared";

export type { UploadFailureReason };

export const UPLOAD_TIMEOUT_MS = 15_000;
export const MAX_UPLOAD_JSON_BYTES = 32 * 1024 * 1024; // 32 MiB
export const STALE_SENDING_MS = UPLOAD_TIMEOUT_MS + 5_000;

export const SEND_FAILURE_MESSAGE =
  "We could not send your recording. Nothing was sent. Please try again.";

export const SEND_UNCONFIRMED_MESSAGE =
  "We could not confirm that your recording arrived. Please try again.";

export function hasApprovedReview(session: RecordedSession | undefined): boolean {
  return (
    session?.review?.approved === true &&
    typeof session.review.reviewedAt === "number" &&
    Number.isFinite(session.review.reviewedAt) &&
    session.review.reviewedAt > 0
  );
}

export type UploadResult =
  | { ok: true; recordingId: string; draftId?: string }
  | {
      ok: false;
      reason: UploadFailureReason;
      status?: number;
      error: string;
    };

export interface UploadOptions {
  backendUrl: string;
  session: RecordedSession;
  fetchFn: typeof fetch;
  timeoutMs?: number;
}

export function errorMessage(e: unknown): string {
  if (e instanceof Error) return e.message;
  if (typeof e === "string") return e;
  return String(e);
}

function isAbortError(e: unknown, signal: AbortSignal): boolean {
  if (signal.aborted) return true;
  return (
    typeof e === "object" &&
    e !== null &&
    "name" in e &&
    (e as { name: unknown }).name === "AbortError"
  );
}

export function describeUploadFailure(
  reason: UploadFailureReason,
  status?: number,
): string {
  // Keep technical details in the console only, without recording content.
  if (reason === "timeout" || reason === "network" || reason === "invalid_response") {
    console.warn("[TeachOnce] Upload failed:", { reason, ...(status !== undefined ? { status } : {}) });
    return SEND_UNCONFIRMED_MESSAGE;
  }
  if (reason === "http") {
    console.warn("[TeachOnce] Upload failed:", { reason, ...(status !== undefined ? { status } : {}) });
    return SEND_FAILURE_MESSAGE;
  }
  switch (reason) {
    case "not_reviewed":
      return "This recording has not been reviewed yet. Open Review before sending.";
    case "session_mismatch":
      return "This recording changed while you were reviewing it. Open Review again.";
  }
}

/**
 * POST a cleaned RecordedSession JSON to `${backendUrl}/api/v1/recordings`.
 * Expects HTTP 201 with `{ "recordingId": string }`.
 * Refuses to upload any session without `review.approved === true`.
 */
export async function uploadRecording({
  backendUrl,
  session,
  fetchFn,
  timeoutMs = UPLOAD_TIMEOUT_MS,
}: UploadOptions): Promise<UploadResult> {
  if (!hasApprovedReview(session)) {
    return {
      ok: false,
      reason: "not_reviewed",
      error: "Refused to upload recording without review.approved === true.",
    };
  }

  const url = `${backendUrl.replace(/\/+$/, "")}/api/v1/recordings`;
  const payload = JSON.stringify(session);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    let response: Response;
    try {
      response = await fetchFn(url, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: payload,
        signal: controller.signal,
      });
    } catch (e) {
      if (isAbortError(e, controller.signal)) {
        return {
          ok: false,
          reason: "timeout",
          error: `Upload timed out after ${timeoutMs}ms.`,
        };
      }
      return {
        ok: false,
        reason: "network",
        error: errorMessage(e),
      };
    }

    if (response.status !== 201) {
      return {
        ok: false,
        reason: "http",
        status: response.status,
        error: `Unexpected HTTP status ${response.status}.`,
      };
    }

    let body: unknown;
    try {
      body = await response.json();
    } catch (e) {
      if (isAbortError(e, controller.signal)) {
        return {
          ok: false,
          reason: "timeout",
          error: `Upload timed out after ${timeoutMs}ms.`,
        };
      }
      return {
        ok: false,
        reason: "invalid_response",
        status: response.status,
        error: "Response body was not valid JSON.",
      };
    }

    const recordingId =
      typeof body === "object" && body !== null
        ? (body as { recordingId?: unknown }).recordingId
        : undefined;

    if (typeof recordingId !== "string" || recordingId.length === 0) {
      return {
        ok: false,
        reason: "invalid_response",
        status: response.status,
        error: "Response JSON missing string recordingId.",
      };
    }

    const draftId = (body as { draftId?: unknown }).draftId;
    return {
      ok: true,
      recordingId,
      ...(typeof draftId === "string" && draftId ? { draftId } : {}),
    };
  } finally {
    clearTimeout(timer);
  }
}
