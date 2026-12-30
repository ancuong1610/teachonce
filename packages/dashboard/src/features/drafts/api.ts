/*
 * Client for the draft endpoints (backend/app/drafts.py, prefix /api/v1).
 * Nothing in here reaches the screen as text: the screens map every outcome
 * to plain words.
 */

export type DraftStatus =
  | "drafting"
  | "needs_answers"
  | "ready"
  | "testing"
  | "tested"
  | "approved"
  | "replaced"
  | "rejected"
  | "failed";

export type StepEffect = "read" | "write" | "send";
export type StepApp = "gmail" | "excel" | "sheets" | null;

export interface DraftStep {
  id: string;
  label: string;
  effect: StepEffect;
  app: StepApp;
  origin?: "recorded" | "added" | null;
}

export type AnswerType =
  | "text"
  | "number"
  | "boolean"
  | "single_select"
  | "multi_select"
  | "connection";

export type OptionValue = string | number | boolean;

export interface DraftQuestion {
  id: string;
  text: string;
  reason: string;
  answerType: AnswerType;
  options?: OptionValue[] | null;
  required?: boolean;
  suggestedAnswer?: unknown;
  currentAnswer?: unknown;
}

export interface TrialStep {
  id: string;
  status: "succeeded" | "failed" | "skipped";
  summary: string;
}

export interface TrialResult {
  status: string;
  finishedAt?: string | number | null;
  steps: TrialStep[];
  rowsWritten?: number | null;
  message?: string | null;
}

export interface Draft {
  draftId: string;
  revision: number;
  status: DraftStatus;
  goal: string;
  steps: DraftStep[];
  questions: DraftQuestion[];
  trialResult: TrialResult | null;
  error: { code: string; message: string } | null;
  canRetryTrial?: boolean;
  replacesDraftId?: string | null;
  replacedByDraftId?: string | null;
}

export interface DraftListItem {
  draftId: string;
  revision: number;
  status: DraftStatus;
  goal: string;
  steps: DraftStep[];
  replacesDraftId?: string | null;
  trialResult?: { status: string } | null;
  createdAt?: string | null;
}

export interface DraftStatusResponse {
  draftId: string;
  revision: number;
  status: DraftStatus;
}

export interface AnswerValue {
  questionId: string;
  value: string | number | boolean | OptionValue[];
}

export class ApiError extends Error {
  /** `network` = the request never got an answer. */
  readonly kind: "network" | "http";
  readonly status: number;
  readonly code: string | null;
  readonly detail: string | null;
  /** Set when a refusal is about one app, e.g. it is not connected. */
  readonly app: string | null;
  constructor(
    kind: "network" | "http",
    status: number,
    code: string | null = null,
    detail: string | null = null,
    app: string | null = null,
  ) {
    super(kind === "network" ? "network" : `http ${status}`);
    this.kind = kind;
    this.status = status;
    this.code = code;
    this.detail = detail;
    this.app = app;
  }
}

const ORIGIN = (import.meta.env.VITE_TEACHONCE_API_URL ?? "http://localhost:8000").replace(
  /\/+$/,
  "",
);
const BASE = `${ORIGIN}/api/v1`;

export async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      headers: init?.body ? { "Content-Type": "application/json" } : undefined,
    });
  } catch {
    throw new ApiError("network", 0);
  }
  if (!res.ok) {
    let code: string | null = null;
    let detail: string | null = null;
    let app: string | null = null;
    try {
      const body = (await res.json()) as { detail?: unknown };
      if (body && typeof body === "object") {
        if (typeof body.detail === "string") {
          detail = body.detail;
        } else if (
          body.detail &&
          typeof body.detail === "object" &&
          typeof (body.detail as { code?: unknown }).code === "string"
        ) {
          code = (body.detail as { code: string }).code;
          const named = (body.detail as { app?: unknown }).app;
          if (typeof named === "string") app = named;
        }
      }
    } catch {
      /* Body may be empty or not JSON. */
    }
    throw new ApiError("http", res.status, code, detail, app);
  }
  if (res.status === 204) return undefined as T;
  try {
    return (await res.json()) as T;
  } catch {
    /* A good status with an unreadable body is as useless as no answer. */
    throw new ApiError("network", 0);
  }
}

const post = (path: string, body: unknown) =>
  call<unknown>(path, { method: "POST", body: JSON.stringify(body) });

export const createDraft = (recordingId: string) =>
  post("/drafts", { recordingId }) as Promise<{ draftId: string }>;

export const listDrafts = () =>
  call<DraftListItem[]>("/drafts");

export const getDraft = (draftId: string) =>
  call<Draft>(`/drafts/${encodeURIComponent(draftId)}`);

export const sendAnswers = (draftId: string, revision: number, answers: AnswerValue[]) =>
  post(`/drafts/${encodeURIComponent(draftId)}/answers`, { revision, answers }) as Promise<DraftStatusResponse>;

export const startTrial = (draftId: string, revision: number) =>
  post(`/drafts/${encodeURIComponent(draftId)}/trial`, { revision, confirmed: true }) as Promise<DraftStatusResponse>;

/** One real email and the row it would add. Nothing is written or saved. */
export interface Preview {
  emailCount: number;
  email: Record<string, string> | null;
  columns: { name: string; source: string | null; value: string }[] | null;
}

export const getPreview = (draftId: string, revision: number) =>
  post(`/drafts/${encodeURIComponent(draftId)}/preview`, { revision }) as Promise<Preview>;

export const decide = (draftId: string, revision: number, decision: "approve" | "reject") =>
  post(`/drafts/${encodeURIComponent(draftId)}/decision`, { revision, decision }) as Promise<Draft>;

export const requestChange = (draftId: string, revision: number, message: string) =>
  post(`/drafts/${encodeURIComponent(draftId)}/changes`, { revision, message }) as Promise<{
    draftId: string;
    status: DraftStatus;
  }>;

/* ---------- which draft belongs to which recording ---------- */

const KEY_FOR = (recordingId: string) => `teachonce:draft-for:${recordingId}`;
const KEY_OF = (draftId: string) => `teachonce:recording-of:${draftId}`;

function store(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export const draftForRecording = (recordingId: string) => store()?.getItem(KEY_FOR(recordingId)) ?? null;
export const recordingOfDraft = (draftId: string) => store()?.getItem(KEY_OF(draftId)) ?? null;

export function rememberRecordingForDraft(draftId: string, recordingId: string) {
  store()?.setItem(KEY_OF(draftId), recordingId);
}

export function forgetRecording(recordingId: string) {
  const s = store();
  const id = s?.getItem(KEY_FOR(recordingId));
  s?.removeItem(KEY_FOR(recordingId));
  if (id) s?.removeItem(KEY_OF(id));
}

/*
 * One create call per recording, however many times and in however many tabs
 * the page asks (React strict mode mounts twice). The draft id is shared through
 * localStorage; a lock across tabs covers the time before it is written.
 */
const inFlight = new Map<string, Promise<string>>();

async function createOnce(recordingId: string): Promise<string> {
  /* Another tab may have finished while this one waited for the lock. */
  const known = draftForRecording(recordingId);
  if (known) return known;
  const { draftId } = await createDraft(recordingId);
  const s = store();
  s?.setItem(KEY_FOR(recordingId), draftId);
  s?.setItem(KEY_OF(draftId), recordingId);
  return draftId;
}

export function draftIdForRecording(recordingId: string): Promise<string> {
  const known = draftForRecording(recordingId);
  if (known) return Promise.resolve(known);
  const running = inFlight.get(recordingId);
  if (running) return running;
  const create = () => createOnce(recordingId);
  /* `await` flattens what the lock's typing wraps twice. */
  const locked = async () =>
    navigator.locks ? await navigator.locks.request(KEY_FOR(recordingId), create) : await create();
  const p = locked().finally(() => inFlight.delete(recordingId));
  inFlight.set(recordingId, p);
  return p;
}
