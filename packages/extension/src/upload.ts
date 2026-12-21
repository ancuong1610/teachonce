import type { RecordedSession } from "@teachonce/shared";

export const UPLOAD_TIMEOUT_MS = 15_000;

export type UploadFailureReason =
  | "http"
  | "network"
  | "timeout"
  | "invalid_response";

export type UploadResult =
  | { ok: true; recordingId: string }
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
  switch (reason) {
    case "http":
      return status !== undefined
        ? `The back end rejected the upload (HTTP ${status}).`
        : "The back end rejected the upload.";
    case "network":
      return "Could not reach the back end.";
    case "timeout":
      return "The upload timed out before the back end responded.";
    case "invalid_response":
      return "The back end returned an unexpected response.";
  }
}

/**
 * POST a finished RecordedSession JSON to `${backendUrl}/api/v1/recordings`.
 * Expects HTTP 201 with `{ "recordingId": string }`.
 */
export async function uploadRecording({
  backendUrl,
  session,
  fetchFn,
  timeoutMs = UPLOAD_TIMEOUT_MS,
}: UploadOptions): Promise<UploadResult> {
  const url = `${backendUrl.replace(/\/+$/, "")}/api/v1/recordings`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    let response: Response;
    try {
      response = await fetchFn(url, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(session),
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

    return { ok: true, recordingId };
  } finally {
    clearTimeout(timer);
  }
}
