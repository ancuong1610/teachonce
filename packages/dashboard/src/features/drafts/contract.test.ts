/*
 * The dashboard's API client against the real backend app. Skipped unless
 * scripts/contract-test.mjs started the server (`npm run test:contract`).
 *
 * Each response is checked against the TypeScript type the screens read: a
 * spec must name every field of its type, so adding one there without the
 * backend sending it fails to typecheck or fails here. `unread` lists what the
 * backend sends and no screen reads; anything else new fails the test.
 */
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { uploadRecording } from "../../../../extension/src/upload";
import { refusalText } from "./activation";
import * as api from "./api";
import { needsSignIn } from "./connections";
import { classify } from "./recordingProblem";
import * as runs from "./runsApi";

const SERVER = process.env.CONTRACT_API_URL;
const ORIGIN = "http://localhost:5173";

type Check = (v: unknown) => boolean;
type Spec<T> = { [K in keyof Required<T>]: Check };

const str: Check = (v) => typeof v === "string";
const num: Check = (v) => typeof v === "number";
const bool: Check = (v) => typeof v === "boolean";
const oneOf = (...values: unknown[]): Check => (v) => values.includes(v);
const nullable = (c: Check): Check => (v) => v === null || c(v);
const optional = (c: Check): Check => (v) => v === undefined || c(v);
const listOf = (c: Check): Check => (v) => Array.isArray(v) && v.every(c);
const any: Check = () => true;

function matches<T>(value: unknown, spec: Spec<T>, unread: string[] = []) {
  const got = value as Record<string, unknown>;
  const checks = spec as Record<string, Check>;
  const wrong = Object.keys(checks).filter((key) => !checks[key](got[key]));
  expect(wrong, `fields the screens cannot read in ${JSON.stringify(got)}`).toEqual([]);
  const extra = Object.keys(got).filter((key) => !(key in checks) && !unread.includes(key));
  expect(extra, "fields the backend sends that the type does not know").toEqual([]);
}

const STATUSES: api.DraftStatus[] = [
  "drafting", "needs_answers", "ready", "testing", "tested", "approved", "replaced", "rejected", "failed",
];
const step: Spec<api.DraftStep> = {
  id: str, label: str, effect: oneOf("read", "write", "send"), app: oneOf("gmail", "excel", "sheets", null),
  origin: optional(nullable(oneOf("recorded", "added"))),
};
const stepOk: Check = (v) => (matches<api.DraftStep>(v, step), true);
const question: Spec<api.DraftQuestion> = {
  id: str, text: str, reason: str,
  answerType: oneOf("text", "number", "boolean", "single_select", "multi_select", "connection"),
  options: optional(nullable(listOf((v) => str(v) || num(v) || bool(v)))), required: optional(bool),
  suggestedAnswer: any, currentAnswer: any,
};
const trial: Spec<api.TrialResult> = {
  status: oneOf("succeeded", "failed"),
  finishedAt: optional(nullable((v) => str(v) || num(v))),
  steps: listOf((v) => (matches<api.TrialStep>(v, {
    id: str, status: oneOf("succeeded", "failed", "skipped"), summary: str,
  }), true)),
  rowsWritten: optional(nullable(num)),
  message: optional(nullable(str)),
};
const draft: Spec<api.Draft> = {
  draftId: str, revision: num, status: oneOf(...STATUSES), goal: str,
  steps: listOf(stepOk),
  questions: listOf((v) => (matches<api.DraftQuestion>(v, question), true)),
  trialResult: nullable((v) => (matches<api.TrialResult>(v, trial), true)),
  error: nullable((v) => (matches<NonNullable<api.Draft["error"]>>(v, { code: str, message: str }), true)),
  canRetryTrial: optional(bool),
  replacesDraftId: optional(nullable(str)),
  replacedByDraftId: optional(nullable(str)),
};
const listItem: Spec<api.DraftListItem> = {
  draftId: str, revision: num, status: oneOf(...STATUSES), goal: str, steps: listOf(stepOk),
  replacesDraftId: optional(nullable(str)),
  trialResult: optional(nullable((v) => (matches<{ status: string }>(v, { status: oneOf("succeeded", "failed") }), true))),
  createdAt: optional(nullable(str)),
};
const statusOnly: Spec<api.DraftStatusResponse> = { draftId: str, revision: num, status: oneOf(...STATUSES) };
const run: Spec<runs.RunRecord> = {
  runId: str, draftId: str, trigger: oneOf("manual", "schedule"),
  status: oneOf("running", "succeeded", "failed"), startedAt: str, finishedAt: nullable(str),
  counts: nullable((v) => (matches<runs.RunCounts>(v, { found: num, written: num, skipped: num }), true)),
  error: nullable((v) => (matches<runs.RunError>(v, { code: str, message: str }), true)),
  needsReview: optional(bool),
  held: optional(listOf((v) => (matches<NonNullable<runs.RunRecord["held"]>[number]>(
    v, { sender: str, subject: str }), true))),
  notDone: optional(num),
  summaryEmail: optional(oneOf("sent", "not_sent")),
  noNewInvoicesEmail: optional(oneOf("attempted", "sent")),
};
const RUN_UNREAD = ["reconnectApp", "failureEmail"];
const schedule: Spec<runs.ScheduleState> = { enabled: bool, time: str, timezone: str, nextRunAt: nullable(str) };
const connection: Spec<runs.ConnectionEntry> = {
  app: oneOf("gmail", "excel", "sheets"),
  status: oneOf("connected", "not_checked", "not_connected", "reconnect"),
  grantStatus: optional(oneOf("unavailable", "not_connected", "granted", "reconnect")),
  account: optional(str),
};

async function refusal(request: Promise<unknown>): Promise<api.ApiError> {
  const error = await request.then(() => null, (e: unknown) => e);
  expect(error, "expected the backend to refuse").toBeInstanceOf(api.ApiError);
  return error as api.ApiError;
}
async function setup(world: object) {
  const res = await fetch(`${SERVER}/__contract__/setup`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(world),
  });
  if (!res.ok) throw new Error(`setup failed: ${res.status}`);
}

/* A sent recording, built and uploaded the way the extension does it. */
async function upload(allowedForAI = true): Promise<string> {
  const now = Date.now();
  const result = await uploadRecording({
    backendUrl: SERVER!,
    fetchFn: fetch,
    session: {
      id: crypto.randomUUID(), version: "1.0", workflowName: "Invented invoices",
      href: "https://mail.example.test/", startedAt: now, endedAt: now + 2,
      events: [{ type: 4, timestamp: now, data: { href: "https://mail.example.test/" } }],
      phases: [{ id: "p1", at: now, title: "Review invented invoices" }], captures: [],
      privacy: {
        maskAllInputs: true, maskTextClass: "rr-mask", blockClass: "rr-block",
        ignoreClass: "rr-ignore", collectFonts: false,
      },
      review: { approved: true, allowedForAI, taskDescription: "Copy invented rows.", reviewedAt: now + 3 },
    } as never,
  });
  if (!result.ok) throw new Error(`upload failed: ${result.error}`);
  return result.recordingId;
}

/* The server runs background work after the response, so wait for it. */
async function settled(draftId: string): Promise<api.Draft> {
  for (let i = 0; i < 100; i++) {
    const d = await api.getDraft(draftId);
    if (d.status !== "drafting" && d.status !== "testing") return d;
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error("the draft never settled");
}
async function finished(runId: string): Promise<runs.RunRecord> {
  for (let i = 0; i < 100; i++) {
    const r = await runs.getRun(runId);
    if (r.status !== "running") return r;
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error("the run never finished");
}

async function approvedDraft(): Promise<api.Draft> {
  const { draftId } = await api.createDraft(await upload());
  const asked = await settled(draftId);
  await api.sendAnswers(draftId, asked.revision, [{ questionId: "q_duplicates", value: "Skip duplicates" }]);
  const ready = await settled(draftId);
  await api.startTrial(draftId, ready.revision);
  const tested = await settled(draftId);
  return api.decide(draftId, tested.revision, "approve");
}

describe.skipIf(!SERVER)("UI and backend contract", () => {
  const realFetch = globalThis.fetch;
  beforeAll(() => {
    /* A browser adds Origin by itself; the backend checks it. */
    globalThis.fetch = (input, init) => {
      const headers = new Headers(init?.headers);
      headers.set("origin", ORIGIN);
      return realFetch(input, { ...init, headers });
    };
  });
  afterAll(() => {
    globalThis.fetch = realFetch;
  });

  it("takes a recording through questions, trial, approval and a change", async () => {
    await setup({});
    const created = await api.createDraft(await upload());
    matches<{ draftId: string }>(created, { draftId: str }, ["status"]);
    const id = created.draftId;

    const asked = await settled(id);
    matches<api.Draft>(asked, draft);
    expect(asked.status).toBe("needs_answers");

    const answered = await api.sendAnswers(id, asked.revision, [
      { questionId: asked.questions[0].id, value: "Skip duplicates" },
    ]);
    matches<api.DraftStatusResponse>(answered, statusOnly);
    const ready = await settled(id);
    matches<api.Draft>(ready, draft);
    expect(ready.status).toBe("ready");

    const preview = await refusal(api.getPreview(id, ready.revision));
    expect([preview.status, preview.code]).toEqual([409, "preview_unavailable"]);

    matches<api.DraftStatusResponse>(await api.startTrial(id, ready.revision), statusOnly);
    const tested = await settled(id);
    matches<api.Draft>(tested, draft);
    expect(tested.trialResult?.steps.length).toBeGreaterThan(0);
    /* The screen offers Approve on exactly this, and the turn-on card on "sheets". */
    expect(tested.trialResult?.status).toBe("succeeded");
    expect(tested.steps.map((s) => s.app)).toContain("sheets");

    const approved = await api.decide(id, tested.revision, "approve");
    matches<api.Draft>(approved, draft);
    expect(approved.status).toBe("approved");

    const change = await api.requestChange(id, approved.revision, "Also keep the received date.");
    matches<{ draftId: string; status: api.DraftStatus }>(change, { draftId: str, status: oneOf(...STATUSES) });
    const replacement = await settled(change.draftId);
    matches<api.Draft>(replacement, draft);
    expect(replacement.replacesDraftId).toBe(id);
    const rejected = await api.decide(replacement.draftId, replacement.revision, "reject");
    matches<api.Draft>(rejected, draft);

    const items = await api.listDrafts();
    expect(items.map((i) => i.draftId)).toContain(id);
    items.forEach((item) => matches<api.DraftListItem>(item, listItem));
  });

  it("refuses bad draft requests in the way the screens expect", async () => {
    await setup({});
    const missing = "0".repeat(32);
    expect((await refusal(api.getDraft(missing))).status).toBe(404);
    expect(classify(await refusal(api.createDraft(missing)))).toBe("notfound");
    expect(classify(await refusal(api.createDraft("not-an-id")))).toBe("notfound");
    expect(classify(await refusal(api.createDraft(await upload(false))))).toBe("forbidden");

    const approved = await approvedDraft();
    const stale = await refusal(api.startTrial(approved.draftId, approved.revision - 1));
    expect(stale.status).toBe(409);
    expect(stale.detail).toEqual(expect.any(String));
    expect((await refusal(api.sendAnswers(approved.draftId, approved.revision, []))).status).toBe(409);
  });

  it("turns a workflow on, runs it, and reads history and schedule", async () => {
    await setup({ live: true, grants: { gmail: "granted", sheets: "granted" } });
    const { draftId, revision } = await approvedDraft();

    const early = await refusal(runs.startRun(draftId, revision));
    expect([early.status, early.code]).toEqual([409, "activation_required"]);
    expect(refusalText(early.code)).not.toBeNull();

    const gate = await runs.getActivation(draftId, revision);
    matches<runs.ActivationSummary>(gate, {
      activated: bool, liveEnabled: bool, snapshotToken: str,
      summary: (v) => {
        matches<runs.ActivationSummary["summary"]>(v, {
          accounts: listOf((a) => (matches<runs.ActivationSummary["summary"]["accounts"][number]>(
            a, { app: oneOf("gmail", "sheets"), account: nullable(str) }), true)),
          target: (t) => {
            matches<runs.ActivationSummary["summary"]["target"]>(
              t, { sheetName: str, url: str, title: nullable(str) }, ["app", "spreadsheetId"]);
            return true;
          },
          effects: listOf(oneOf("read", "append", "label", "send")),
          recipient: nullable(str),
        }, ["labelName"]);
        return true;
      },
    }, ["draftId", "revision", "expiresAt"]);

    const bad = await refusal(runs.activate(draftId, revision, "wrong-token"));
    expect([bad.status, bad.code]).toEqual([409, "activation_expired"]);
    expect(refusalText(bad.code)).not.toBeNull();

    matches<runs.ActivationState>(
      await runs.activate(draftId, revision, gate.snapshotToken),
      { activated: bool, liveEnabled: bool }, ["draftId", "revision"]);

    const started = await runs.startRun(draftId, revision);
    matches<runs.StartRunResponse>(started, { runId: str, status: oneOf("running") });
    const done = await finished(started.runId);
    matches<runs.RunRecord>(done, run, RUN_UNREAD);
    expect(done.status).toBe("succeeded");
    const history = await runs.listDraftRuns(draftId, 5);
    expect(history.map((r) => r.runId)).toEqual([started.runId]);
    history.forEach((r) => matches<runs.RunRecord>(r, run, RUN_UNREAD));

    matches<runs.ScheduleState>(await runs.getSchedule(draftId), schedule);
    const saved = await runs.saveSchedule(draftId, {
      revision, enabled: true, time: "08:30", timezone: "Europe/Berlin",
    });
    matches<runs.ScheduleState>(saved, schedule);
    expect([saved.enabled, saved.time]).toEqual([true, "08:30"]);
    const badTime = await refusal(runs.saveSchedule(draftId, {
      revision, enabled: true, time: "25:99", timezone: "Europe/Berlin",
    }));
    expect(badTime.status).toBe(422);
  });

  it("reports held emails and a run that needs a check", async () => {
    await setup({ live: true, outcome: "held", grants: { gmail: "granted", sheets: "granted" } });
    const { draftId, revision } = await approvedDraft();
    const gate = await runs.getActivation(draftId, revision);
    await runs.activate(draftId, revision, gate.snapshotToken);
    const { runId } = await runs.startRun(draftId, revision);
    const done = await finished(runId);
    matches<runs.RunRecord>(done, run, RUN_UNREAD);
    expect(done.needsReview).toBe(true);
    expect(done.error?.code).toBe("run_outcome_unknown");
    expect(done.held).toHaveLength(1);
    expect([done.notDone, done.summaryEmail]).toEqual([1, "not_sent"]);

    const blocked = await refusal(runs.startRun(draftId, revision));
    expect([blocked.status, blocked.code]).toEqual([409, "run_active"]);
    expect(refusalText(blocked.code)).not.toBeNull();
    /* Too soon after the run: the server still holds it. */
    expect((await refusal(runs.acknowledgeRun(runId))).status).toBe(409);
  });

  it("says that real runs are off", async () => {
    await setup({});
    const { draftId, revision } = await approvedDraft();
    const off = await refusal(runs.startRun(draftId, revision));
    expect([off.status, off.code]).toEqual([503, "run_not_configured"]);
    expect((await refusal(runs.getRun("0".repeat(32)))).status).toBe(404);
  });

  it("describes connections and asks for a new sign-in", async () => {
    await setup({ signIn: true, grants: { gmail: "reconnect", sheets: "granted" } });
    const list = await runs.getConnections();
    list.forEach((c) => matches<runs.ConnectionEntry>(c, connection));
    expect(list.map((c) => c.app)).toEqual(["gmail", "sheets"]);
    expect(needsSignIn(list, ["gmail", "sheets"])).toEqual(["gmail"]);

    const start = await runs.startConnection("gmail", "gmail@example.test");
    matches<{ authorizeUrl: string }>(start, { authorizeUrl: (v) => str(v) && String(v).startsWith("https://") });
    const hint = await refusal(runs.startConnection("gmail", "no-at-sign"));
    expect([hint.status, hint.code]).toEqual([422, "invalid_account_hint"]);
    await expect(runs.removeConnection("gmail")).resolves.toBeUndefined();
    expect((await runs.getConnections())[0].grantStatus).toBe("not_connected");

    await setup({});
    const off = await refusal(runs.startConnection("gmail"));
    expect([off.status, off.code]).toEqual([503, "connections_unavailable"]);
  });
  it("shows a preview and says when Gmail needs a new sign-in", async () => {
    await setup({ preview: "ok" });
    const { draftId } = await api.createDraft(await upload());
    const asked = await settled(draftId);
    await api.sendAnswers(draftId, asked.revision, [{ questionId: "q_duplicates", value: "Skip duplicates" }]);
    const ready = await settled(draftId);
    matches<api.Preview>(await api.getPreview(draftId, ready.revision), {
      emailCount: num,
      /* The names previewModel.ts looks up. */
      email: nullable((v) => (matches<Record<"From" | "Subject" | "internalDate" | "snippet", string>>(
        v, { From: str, Subject: str, internalDate: str, snippet: str }), true)),
      columns: nullable(listOf((c) => (matches<NonNullable<api.Preview["columns"]>[number]>(
        c, { name: str, source: nullable(str), value: str }), true))),
    });

    await setup({ preview: "expired" });
    const expired = await refusal(api.getPreview(draftId, ready.revision));
    expect([expired.status, expired.code]).toEqual([502, "reconnect"]);
  });

  it("names every other reason a workflow cannot be turned on or run", async () => {
    const world = { live: true, grants: { gmail: "granted", sheets: "granted" } };
    await setup(world);
    const { draftId, revision } = await approvedDraft();
    const gate = await runs.getActivation(draftId, revision);
    await runs.activate(draftId, revision, gate.snapshotToken);

    const refused = async (change: object, code: string) => {
      await setup({ ...world, ...change });
      const error = await refusal(runs.startRun(draftId, revision));
      expect([error.status, error.code]).toEqual([409, code]);
      expect(refusalText(error.code, error.app)).not.toBeNull();
      return error;
    };
    await refused({ sheet: "Another tab" }, "activation_drift");
    await refused({ outdated: "Record the task again." }, "draft_outdated");

    await setup({ ...world, grants: { gmail: "granted", sheets: "reconnect" } });
    const needed = await refusal(runs.getActivation(draftId, revision));
    expect([needed.status, needed.code, needed.app]).toEqual([409, "connection_needed", "sheets"]);
    expect(refusalText(needed.code, needed.app)).toContain("Google Sheets");
  });

  it("reports a failed test run so it can be tried again", async () => {
    await setup({ trialFails: true });
    const { draftId } = await api.createDraft(await upload());
    const asked = await settled(draftId);
    await api.sendAnswers(draftId, asked.revision, [{ questionId: "q_duplicates", value: "Skip duplicates" }]);
    const ready = await settled(draftId);
    await api.startTrial(draftId, ready.revision);
    const failed = await settled(draftId);
    matches<api.Draft>(failed, draft);
    expect([failed.status, failed.canRetryTrial]).toEqual(["failed", true]);
    expect(failed.error?.code).toEqual(expect.any(String));
  });

  it("replaces an approved workflow with an approved change", async () => {
    await setup({});
    const old = await approvedDraft();
    const change = await api.requestChange(old.draftId, old.revision, "Also keep the received date.");
    const asked = await settled(change.draftId);
    await api.sendAnswers(change.draftId, asked.revision, [
      { questionId: "q_columns", value: ["From", "Subject"] },
    ]);
    const ready = await settled(change.draftId);
    await api.startTrial(change.draftId, ready.revision);
    const tested = await settled(change.draftId);
    matches<api.Draft>(await api.decide(change.draftId, tested.revision, "approve"), draft);
    const replaced = await api.getDraft(old.draftId);
    matches<api.Draft>(replaced, draft);
    expect([replaced.status, replaced.replacedByDraftId]).toEqual(["replaced", change.draftId]);
  });

  /* Node does not enforce CORS, a browser does: ask what the browser would ask. */
  it("lets the dashboard's origin send what the client sends", async () => {
    for (const method of ["POST", "PUT", "DELETE"]) {
      const res = await realFetch(`${SERVER}/api/v1/connections/gmail`, {
        method: "OPTIONS",
        headers: {
          origin: ORIGIN,
          "access-control-request-method": method,
          "access-control-request-headers": "content-type",
        },
      });
      expect(res.status).toBe(200);
      expect(res.headers.get("access-control-allow-origin")).toBe(ORIGIN);
      expect(res.headers.get("access-control-allow-credentials")).toBe("true");
    }
  });
});
