/*
 * Real-browser check of the draft review screens (/drafts/new, /drafts/:id).
 *
 * Starts the dashboard (vite) and a stand-in back end on local ports, then goes
 * through: happy path, invalid answer and correction, 409, failed trial,
 * back end down, reload during drafting (no second draft), plus the loading,
 * empty, failed, not found, rejected and unreachable states.
 *
 * Screenshots at 1280 and 375 px width for each state:
 *   /private/tmp/claude-501/s/659126034898/scratchpad/shots-dash/
 *
 * Usage:  node scripts/check-dashboard.mjs
 */
import { chromium } from "playwright";
import { createServer } from "node:http";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const SHOTS = "/private/tmp/claude-501/s/659126034898/scratchpad/shots-dash";
mkdirSync(SHOTS, { recursive: true });

const API_PORT = 8765;
const WEB_PORT = 5199;
const API = `http://127.0.0.1:${API_PORT}`;
const WEB = `http://127.0.0.1:${WEB_PORT}`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** waitForFunction treats the promise of an async callback as true, so poll instead. */
async function until(fn, what, timeout = 15_000) {
  const end = Date.now() + timeout;
  let last;
  while (Date.now() < end) {
    try {
      const v = await fn();
      if (v) return v;
    } catch (e) {
      last = e;
    }
    await sleep(50);
  }
  throw new Error(`Timed out waiting for ${what}${last ? ` (${last.message})` : ""}`);
}

/* ------------------------------------------------------------------ */
/* Stand-in back end                                                   */
/* ------------------------------------------------------------------ */

const STEPS = [
  { id: "s1", label: "Read the newest emails in your inbox", effect: "read", app: "gmail" },
  { id: "s2", label: "Pick out the sender, subject and date", effect: "read", app: null },
  { id: "s3", label: "Add one row per email to your Excel file", effect: "write", app: "excel" },
];
const STEPS_SEND = [...STEPS, { id: "s4", label: "Send a thank-you reply", effect: "send", app: "gmail" }];
const QUESTIONS = [
  { id: "q1", text: "Which Excel file should it add the rows to?", reason: "So it knows where to write.", answerType: "text", options: null, required: true, suggestedAnswer: "Test invoices.xlsx" },
  { id: "q2", text: "How many emails should it read each time?", reason: "A small number keeps the first try safe.", answerType: "number", options: null, required: true, suggestedAnswer: 5 },
  { id: "q3", text: "Should it skip emails you have already read?", reason: "Otherwise the same email could be added twice.", answerType: "boolean", options: null, required: true, suggestedAnswer: true },
  { id: "q4", text: "Which inbox folder should it look in?", reason: "You recorded this in your Inbox folder.", answerType: "single_select", options: ["Inbox", "Invoices", "Archive"], required: true, suggestedAnswer: "Inbox" },
];
const TRIAL_OK = {
  status: "succeeded",
  finishedAt: "2026-12-21T10:00:00Z",
  steps: [
    { id: "s1", status: "succeeded", summary: "Read 5 emails." },
    { id: "s2", status: "succeeded", summary: "Found sender, subject and date." },
    { id: "s3", status: "succeeded", summary: "Added 5 rows." },
  ],
  rowsWritten: 5,
  message: "All steps worked on your test file.",
};
const TRIAL_BAD = {
  status: "failed",
  finishedAt: "2026-12-21T10:00:00Z",
  steps: [
    { id: "s1", status: "succeeded", summary: "Read 5 emails." },
    { id: "s2", status: "failed", summary: "Could not find the date." },
    { id: "s3", status: "skipped", summary: "" },
    { id: "s4", status: "skipped", summary: "" },
  ],
  rowsWritten: 0,
  message: "The trial stopped at step 2. Nothing was added.",
};

function makeBackend() {
  const drafts = new Map();
  const state = {
    creates: {},
    gets: 0,
    getsByDraft: new Map(),
    posts: [],
    trialPosts: 0,
    answerPosts: 0,
    changePosts: 0,
    runPosts: 0,
    schedulePuts: 0,
    runs: new Map(),
    runsByDraft: new Map(),
    schedules: new Map(),
    connections: [
      { app: "gmail", status: "connected" },
      { app: "excel", status: "not_checked" },
    ],
    failMode: {},
    delayFirstGet: new Set(),
    failNextGet: new Set(),
    staleNextGet: new Map(),
    decisionMode: new Map(),
    getStatusOverride: new Map(),
  };
  let n = 0;
  let rn = 0;

  const view = (d) => ({
    draftId: d.draftId, revision: d.revision, status: d.status, goal: d.goal,
    steps: d.steps, questions: d.questions, trialResult: d.trialResult, error: d.error,
    replacesDraftId: d.replacesDraftId ?? null,
    replacedByDraftId: d.replacedByDraftId ?? null,
    ...(d.canRetryTrial !== undefined ? { canRetryTrial: d.canRetryTrial } : {}),
  });
  const go = (d, patch) => Object.assign(d, patch, { revision: d.revision + 1 });
  const later = (ms, fn) => setTimeout(fn, ms);

  const QUESTIONS_TYPED = [
    { id: "qb", text: "Should it skip emails you have already read?", reason: "Avoid duplicates.", answerType: "boolean", options: null, required: true, suggestedAnswer: true },
    { id: "qnum", text: "How many emails should it read each time?", reason: "Small number is safe.", answerType: "number", options: null, required: true, suggestedAnswer: 5 },
    { id: "qsel", text: "Pick a priority level.", reason: "Used for sorting.", answerType: "single_select", options: [1, 2, 3], required: true, suggestedAnswer: 2 },
    { id: "qmul", text: "Which days should it run?", reason: "Choose weekdays.", answerType: "multi_select", options: [1, 2, 3], required: true, suggestedAnswer: [1, 99] },
  ];

  function create(rec) {
    const d = {
      draftId: `d${++n}x${Math.random().toString(16).slice(2, 8)}`, recordingId: rec, revision: 1,
      status: "drafting", goal: "", steps: [], questions: [], trialResult: null, error: null,
      attempts: 0, first409: true,
    };
    drafts.set(d.draftId, d);
    const goal = "Read new invoice emails and list them in your test Excel file.";
    if (rec === "rec-happy" || rec === "rec-invalid" || rec === "rec-slow")
      later(1300, () => go(d, { status: "needs_answers", goal, steps: STEPS, questions: QUESTIONS }));
    else if (rec === "rec-typed")
      later(300, () => go(d, { status: "needs_answers", goal, steps: STEPS, questions: QUESTIONS_TYPED }));
    else if (rec === "rec-reload" || rec === "rec-down")
      later(rec === "rec-down" ? 6500 : 4000, () => go(d, { status: "needs_answers", goal, steps: STEPS, questions: QUESTIONS }));
    else if (rec === "rec-409" || rec === "rec-failtrial" || rec === "rec-reject" || rec === "rec-postfail" || rec === "rec-change-ready" || rec === "rec-change-409" || rec === "rec-change-422")
      later(300, () => go(d, { status: "ready", goal, steps: rec === "rec-failtrial" ? STEPS_SEND : STEPS }));
    else if (rec === "rec-change-approved" || rec === "rec-run-ok" || rec === "rec-run-fail" || rec === "rec-run-unknown")
      later(300, () => go(d, { status: "approved", goal, steps: STEPS, trialResult: TRIAL_OK }));
    else if (rec === "rec-change-fail")
      later(300, () => go(d, { status: "tested", goal, steps: STEPS, trialResult: TRIAL_OK }));
    else if (rec === "rec-tested-err")
      later(300, () => go(d, {
        status: "tested", goal, steps: STEPS, trialResult: TRIAL_BAD,
        error: { code: "trial_not_configured", message: "The test Excel file is not connected yet." },
      }));
    else if (rec === "rec-fail-retry")
      later(300, () => go(d, {
        status: "failed", goal, steps: STEPS, canRetryTrial: true,
        error: { code: "trial_timeout", message: "The trial timed out. You can try again." },
      }));
    else if (rec === "rec-fail")
      later(1300, () => go(d, { status: "failed", error: { code: "provider_error", message: "Draft processing failed. Please try again." } }));
    return d;
  }

  async function handle(req, res) {
    const cors = {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Headers": "Content-Type",
      "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
    };
    const send = (code, body) => {
      res.writeHead(code, { ...cors, "Content-Type": "application/json" });
      res.end(JSON.stringify(body));
    };
    if (req.method === "OPTIONS") return send(204, {});
    let raw = "";
    for await (const c of req) raw += c;
    const body = raw ? JSON.parse(raw) : null;
    const url = new URL(req.url, API);
    const parts = url.pathname.replace(/^\/api\/v1\//, "").split("/");
    if (req.method === "POST") state.posts.push({ path: url.pathname, body });

    if (parts[0] === "connections" && req.method === "GET") {
      if (state.failMode.connectionsStatus) return send(state.failMode.connectionsStatus, { detail: "connections unavailable" });
      return send(200, state.connections);
    }
    if (parts[0] === "runs" && parts.length === 3 && parts[2] === "acknowledge" && req.method === "POST") {
      const r = state.runs.get(parts[1]);
      if (!r) return send(404, { detail: "Run not found" });
      if (state.failMode.ackStatus) {
        return send(state.failMode.ackStatus, { detail: "still checking" });
      }
      r.needsReview = false;
      return send(200, r);
    }
    if (parts[0] === "runs" && parts.length === 2 && req.method === "GET") {
      const r = state.runs.get(parts[1]);
      if (!r) return send(404, { detail: "Run not found" });
      return send(200, r);
    }
    if (parts[0] !== "drafts") return send(404, { detail: "nope" });
    if (req.method === "POST" && parts.length === 1) {
      const rec = body.recordingId;
      if (rec === "rec-unknown") return send(404, { detail: "Recording not found" });
      if (rec === "rec-forbidden") return send(403, { detail: "Recording is not approved for AI use" });
      state.creates[rec] = (state.creates[rec] ?? 0) + 1;
      /* Slow on purpose, so a second tab asks while the first is still waiting. */
      if (rec === "rec-two-tabs") await sleep(800);
      const d = create(rec);
      if (rec === "rec-slow") state.delayFirstGet.add(d.draftId);
      return send(202, { draftId: d.draftId, revision: 1, status: "drafting" });
    }
    if (req.method === "GET" && parts.length === 1) {
      const listed = [...drafts.values()].filter((x) => x.status !== "rejected" && x.status !== "replaced");
      return send(200, listed.map(({ draftId, revision, status, goal, steps }) => ({ draftId, revision, status, goal, steps })));
    }
    const d = drafts.get(parts[1]);
    if (!d) return send(404, { detail: "Draft not found" });
    if (parts.length === 3 && parts[2] === "runs") {
      if (req.method === "GET") {
        if (state.failMode.runsListStatus) return send(state.failMode.runsListStatus, { detail: "runs unavailable" });
        const limit = Number(url.searchParams.get("limit") || 10);
        const ids = state.runsByDraft.get(d.draftId) ?? [];
        const runs = ids.slice(0, limit).map((id) => state.runs.get(id)).filter(Boolean);
        return send(200, runs);
      }
      if (req.method === "POST") {
        state.runPosts++;
        if (state.failMode.runPostStatus === 503 && state.failMode.runPostCode) {
          return send(503, { detail: { code: state.failMode.runPostCode } });
        }
        if (state.failMode.runPostStatus === 503) {
          return send(503, { detail: { code: "run_not_configured" } });
        }
        if (state.failMode.runPostStatus) {
          return send(state.failMode.runPostStatus, { detail: "run error" });
        }
        if (d.status !== "approved" || body.revision !== d.revision) {
          return send(409, { detail: "Cannot run draft" });
        }
        const ids = state.runsByDraft.get(d.draftId) ?? [];
        if (ids.some((id) => state.runs.get(id)?.status === "running")) {
          return send(409, { detail: "A run is already active" });
        }
        if (ids.some((id) => state.runs.get(id)?.needsReview === true)) {
          return send(409, { detail: "Last run needs review" });
        }
        const runId = `r${++rn}x${Math.random().toString(16).slice(2, 8)}`;
        const run = {
          runId,
          draftId: d.draftId,
          trigger: "manual",
          status: "running",
          startedAt: new Date().toISOString(),
          finishedAt: null,
          counts: null,
          error: null,
          needsReview: false,
        };
        state.runs.set(runId, run);
        state.runsByDraft.set(d.draftId, [runId, ...ids]);
        later(1400, () => {
          if (d.recordingId === "rec-run-fail") {
            Object.assign(run, {
              status: "failed",
              finishedAt: new Date().toISOString(),
              counts: null,
              error: { code: "excel_write_failed", message: "Could not write to your Excel file." },
              needsReview: false,
            });
          } else if (d.recordingId === "rec-run-unknown") {
            Object.assign(run, {
              status: "failed",
              finishedAt: new Date().toISOString(),
              counts: null,
              error: { code: "run_outcome_unknown", message: "We could not tell if the last run finished." },
              needsReview: true,
            });
          } else {
            Object.assign(run, {
              status: "succeeded",
              finishedAt: new Date().toISOString(),
              counts: { found: 5, written: 4, skipped: 1 },
              error: null,
              needsReview: false,
            });
          }
        });
        return send(202, { runId, status: "running" });
      }
    }
    if (parts.length === 3 && parts[2] === "schedule") {
      if (req.method === "GET") {
        if (state.failMode.scheduleGetStatus) return send(state.failMode.scheduleGetStatus, { detail: "schedule unavailable" });
        const cur = state.schedules.get(d.draftId) ?? {
          enabled: false,
          time: "07:00",
          timezone: "UTC",
          nextRunAt: null,
        };
        return send(200, cur);
      }
      if (req.method === "PUT") {
        state.schedulePuts++;
        if (state.failMode.schedulePutStatus === 503 && state.failMode.schedulePutCode) {
          return send(503, { detail: { code: state.failMode.schedulePutCode } });
        }
        if (state.failMode.schedulePutStatus) return send(state.failMode.schedulePutStatus, { detail: "schedule save failed" });
        if (body.revision !== d.revision) return send(409, { detail: "Draft revision is stale" });
        const [hh, mm] = String(body.time || "07:00").split(":").map(Number);
        const nextDate = new Date();
        nextDate.setDate(nextDate.getDate() + 1);
        nextDate.setHours(Number.isFinite(hh) ? hh : 7, Number.isFinite(mm) ? mm : 0, 0, 0);
        const saved = {
          enabled: Boolean(body.enabled),
          time: body.time || "07:00",
          timezone: body.timezone || "UTC",
          nextRunAt: body.enabled ? nextDate.toISOString() : null,
        };
        state.schedules.set(d.draftId, saved);
        return send(200, saved);
      }
    }
    if (req.method === "GET") {
      state.gets++;
      state.getsByDraft.set(d.draftId, (state.getsByDraft.get(d.draftId) ?? 0) + 1);
      if (state.getStatusOverride.has(d.draftId)) {
        return send(state.getStatusOverride.get(d.draftId), { detail: "override error" });
      }
      if (state.failNextGet.delete(d.draftId)) {
        return send(503, { detail: "temporarily unavailable" });
      }
      if (state.staleNextGet.has(d.draftId)) {
        const stale = state.staleNextGet.get(d.draftId);
        state.staleNextGet.delete(d.draftId);
        return send(200, stale);
      }
      if (state.delayFirstGet.delete(d.draftId)) await sleep(1800);
      return send(200, view(d));
    }
    if (body.revision !== d.revision) return send(409, { detail: "Draft revision is stale" });
    const action = parts[2];
    if (action === "answers") {
      state.answerPosts++;
      d.attempts++;
      go(d, { status: "drafting", error: null });
      if (d.recordingId === "rec-invalid" && d.attempts === 1)
        later(900, () => go(d, { status: "needs_answers", error: { code: "invalid_answer", message: "Answer does not match expected type or options" } }));
      else later(900, () => go(d, { status: "ready", error: null }));
      return send(202, { draftId: d.draftId, revision: d.revision, status: d.status });
    }
    if (action === "trial") {
      state.trialPosts++;
      if (d.recordingId === "rec-409" && d.first409) {
        d.first409 = false;
        go(d, { goal: "Read new invoice emails and list them in your test Excel file (updated in another window)." });
        return send(409, { detail: "Draft revision is stale" });
      }
      if (d.recordingId === "rec-postfail") {
        state.failNextGet.add(d.draftId);
      }
      await sleep(300);
      go(d, { status: "testing", trialResult: null, error: null });
      later(2300, () =>
        go(d, { status: "tested", trialResult: d.recordingId === "rec-failtrial" ? TRIAL_BAD : TRIAL_OK }),
      );
      return send(202, { draftId: d.draftId, revision: d.revision, status: d.status });
    }
    if (action === "decision") {
      const mode = state.decisionMode.get(d.draftId);
      if (mode === "503_after_approve") {
        state.decisionMode.delete(d.draftId);
        go(d, { status: "approved" });
        return send(503, { detail: "could not retire old draft" });
      }
      if (mode === "409_other_approved") {
        state.decisionMode.delete(d.draftId);
        return send(409, { detail: "Another change was approved in the meantime." });
      }
      /* Deliberately lax: approves even after a failed trial. The screen must not rely on this. */
      go(d, { status: body.decision === "approve" ? "approved" : "rejected" });
      return send(200, view(d));
    }
    if (action === "changes") {
      if (d.recordingId === "rec-change-409" && d.first409) {
        d.first409 = false;
        go(d, { goal: "Read new invoice emails and list them in your test Excel file (updated elsewhere)." });
        return send(409, { detail: "Draft revision is stale" });
      }
      if (d.recordingId === "rec-change-422" || typeof body.message !== "string" || !body.message.trim() || body.message.length > 500) {
        return send(422, { detail: "Invalid change message" });
      }
      state.changePosts++;
      const next = {
        draftId: `d${++n}x${Math.random().toString(16).slice(2, 8)}`,
        recordingId: d.recordingId,
        revision: 1,
        status: "drafting",
        goal: "Read Acme invoice emails and list them in your test Excel file.",
        steps: STEPS,
        questions: [],
        trialResult: null,
        error: null,
        replacesDraftId: d.draftId,
        attempts: 0,
        first409: false,
      };
      drafts.set(next.draftId, next);
      if (body.message.includes("fail-change-retry")) {
        later(400, () => go(next, { status: "failed", canRetryTrial: true, error: { code: "trial_timeout", message: "The trial timed out. You can try again." } }));
      } else if (body.message.includes("fail-change")) {
        later(400, () => go(next, { status: "failed", error: { code: "change_failed", message: "We could not apply that change." } }));
      } else {
        const changeQuestions = QUESTIONS.map((q) => ({
          ...q,
          currentAnswer: q.suggestedAnswer,
          suggestedAnswer:
            q.id === "q1" ? "Acme invoices.xlsx" : q.id === "q2" ? 10 : q.id === "q3" ? false : "Invoices",
        }));
        later(600, () => go(next, { status: "needs_answers", questions: changeQuestions }));
      }
      return send(202, { draftId: next.draftId, status: next.status });
    }
    return send(404, { detail: "nope" });
  }

  let server;
  const sockets = new Set();
  return {
    state,
    drafts,
    start: () =>
      new Promise((resolve) => {
        server = createServer((req, res) => handle(req, res).catch((e) => { res.writeHead(500); res.end(String(e)); }));
        server.on("connection", (s) => { sockets.add(s); s.on("close", () => sockets.delete(s)); });
        server.listen(API_PORT, "127.0.0.1", resolve);
      }),
    stop: () =>
      new Promise((resolve) => {
        for (const s of sockets) s.destroy();
        server.close(() => resolve());
      }),
  };
}

/* ------------------------------------------------------------------ */
/* Dashboard                                                           */
/* ------------------------------------------------------------------ */

function startDashboard() {
  const vite = join(ROOT, "node_modules", ".bin", "vite");
  const child = spawn(vite, ["--port", String(WEB_PORT), "--strictPort", "--host", "127.0.0.1"], {
    cwd: join(ROOT, "packages", "dashboard"),
    env: { ...process.env, VITE_TEACHONCE_API_URL: API },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let out = "";
  child.stdout.on("data", (c) => (out += c));
  child.stderr.on("data", (c) => (out += c));
  return { child, output: () => out };
}

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

const results = [];
function step(name) {
  results.push(name);
  console.log(`  ok  ${name}`);
}

async function shot(page, name) {
  const small = { width: 375, height: 1500 };
  const big = { width: 1280, height: 1400 };
  await page.setViewportSize(big);
  await page.screenshot({ path: join(SHOTS, `${name}-1280.png`) });
  await page.setViewportSize(small);
  await sleep(120);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  const inner = await page.evaluate(() => {
    const el = document.querySelector("main > div");
    return el ? el.scrollWidth - el.clientWidth : 0;
  });
  assert.ok(overflow <= 0 && inner <= 0, `${name}: horizontal overflow at 375 px (${overflow}/${inner})`);
  await page.screenshot({ path: join(SHOTS, `${name}-375.png`) });
  await page.setViewportSize(big);
}

const h1 = (page) => page.getByRole("heading", { level: 1 });
async function expectTitle(page, text, timeout = 15_000) {
  await until(async () => (await h1(page).first().textContent().catch(() => "")) === text, `title "${text}"`, timeout);
}
async function expectFocusOnTitle(page) {
  await until(
    () => page.evaluate(() => document.activeElement === document.querySelector("h1")),
    "focus on the page title",
    3000,
  );
}
async function noJargon(page) {
  const text = (await page.locator("body").innerText()).toLowerCase();
  for (const bad of ["n8n", "json", "revision", "draftid", "api", "http", "undefined", "null", "[object"]) {
    assert.ok(!new RegExp(`\\b${bad.replace("[", "\\[")}`).test(text), `page text contains "${bad}": ${text.slice(0, 300)}`);
  }
  assert.ok(!/\bd\d+x[0-9a-f]{6}\b/.test(text), "a draft id is visible on the page");
}
const draftIdFromUrl = (page) => new URL(page.url()).pathname.split("/").pop();

async function newPage(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 1400 } });
  const page = await ctx.newPage();
  const problems = [];
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && !/Failed to load resource|net::ERR/.test(m.text())) problems.push(`console: ${m.text()}`);
  });
  return { ctx, page, problems };
}

/* ------------------------------------------------------------------ */
/* Scenarios                                                           */
/* ------------------------------------------------------------------ */

async function fillAll(page) {
  await page.getByLabel(/Which Excel file/).fill("Invoices 2026.xlsx");
  await page.getByLabel(/How many emails/).fill("5");
  await page.getByRole("radio", { name: "Yes" }).check();
  await page.getByLabel(/Which inbox folder/).selectOption("Invoices");
}

async function libraryLanding(browser, be) {
  console.log("library landing");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/library?recording=rec-land`);
  await page.getByText("Your new workflow", { exact: true }).waitFor();
  const id = draftIdFromUrl(page);
  assert.ok(id && id !== "library", "the address now names the draft");
  await page.reload();
  await page.locator('[aria-labelledby^="wf-"]').first().waitFor();
  assert.equal(be.state.creates["rec-land"], 1, "a second draft was created");
  await expectTitle(page, "Working out your workflow");
  step("?recording= creates one draft and opens it beside the list");
  await page.setViewportSize({ width: 375, height: 900 });
  assert.equal(await page.locator('[aria-labelledby^="wf-"]').first().isVisible(), false, "narrow: only the workflow");
  await page.getByRole("link", { name: "All workflows" }).click();
  await page.locator('[aria-labelledby^="wf-"]').first().getByRole("link").click();
  await until(() => new URL(page.url()).pathname === `/drafts/${id}`, "the workflow from the list");
  await page.setViewportSize({ width: 1280, height: 1400 });
  step("a narrow window shows the list or the workflow, one at a time");

  await page.goto(`${WEB}/library?draft=nope`);
  await page.getByText("Looking for your new workflow…").waitFor();
  step("?draft= with an unknown id says it is looking, not that something broke");

  await page.goto(`${WEB}/library?recording=rec-unknown`);
  await page.getByText("We can't find that recording").waitFor();
  step("?recording= that cannot become a draft explains why");
  // The stand-in answers 404 for the two unknown ids; the browser logs those.
  assert.deepEqual(problems.filter((p) => !String(p).includes("404")), []);
  await ctx.close();
}

async function twoTabs(browser, be) {
  console.log("two tabs");
  const { ctx, page } = await newPage(browser);
  const other = await ctx.newPage();
  await Promise.all([page, other].map((p) => p.goto(`${WEB}/library?recording=rec-two-tabs`)));
  await Promise.all([page, other].map((p) => p.getByText("Your new workflow", { exact: true }).waitFor()));
  assert.equal(be.state.creates["rec-two-tabs"], 1, "two tabs made two drafts");
  assert.equal(new URL(page.url()).pathname, new URL(other.url()).pathname);
  step("two tabs on one recording create one draft");
  await ctx.close();
}

async function happy(browser, be) {
  console.log("happy path");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-happy`);
  await until(() => /\/drafts\/(?!new$)[^/]+$/.test(new URL(page.url()).pathname), "redirect to the draft");
  assert.equal(be.state.creates["rec-happy"], 1);
  step("opening /drafts/new?recording= creates one draft and moves to /drafts/:id");
  await expectTitle(page, "Working out your workflow");
  await expectFocusOnTitle(page);
  await shot(page, "happy-1-drafting");
  step("drafting state shows a status and focus is on the title");

  await expectTitle(page, "Check these before you try it");
  await expectFocusOnTitle(page);
  const items = await page.locator("section ol li").allTextContents();
  assert.equal(items.length, 3);
  assert.match(items[2], /Writes to Excel/);
  assert.match(items[0], /Gmail/);
  assert.match(items[0], /Only reads/);
  await noJargon(page);
  await shot(page, "happy-2-questions");
  step("steps are a numbered list with the app name; writing is marked in words");

  // Suggestions are pre-filled; under each filled field show the TeachOnce message and no button.
  assert.equal(await page.getByLabel(/Which Excel file/).inputValue(), "Test invoices.xlsx");
  assert.equal(await page.getByLabel(/How many emails/).inputValue(), "5");
  assert.ok(await page.getByRole("radio", { name: "Yes" }).isChecked());
  assert.equal(await page.getByLabel(/Which inbox folder/).inputValue(), "Inbox");
  assert.equal(await page.locator('[data-pane=detail]').getByText("Suggested by TeachOnce. Change it if it is not right.").count(), 4);
  assert.equal(await page.getByRole("button", { name: "Use the suggestion" }).count(), 0);
  // Clear required fields to verify validation and focus.
  await page.getByLabel(/Which Excel file/).fill("");
  await page.getByLabel(/How many emails/).fill("");
  await page.getByLabel(/Which inbox folder/).selectOption("");
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Please answer this question.").count()) >= 2, "field errors");
  assert.equal(be.state.answerPosts, 0);
  assert.ok(await page.locator('[data-pane=detail]').getByText("Choose one of the options.").isVisible());
  await until(
    () =>
      page.evaluate(() => {
        const el = document.activeElement;
        return el !== null && ["INPUT", "SELECT", "TEXTAREA"].includes(el.tagName) && el.getAttribute("aria-invalid") === "true";
      }),
    "focus on the first invalid input/select/textarea",
    3000,
  );
  await shot(page, "happy-3-field-errors");
  step("pre-filled suggestions show helper text; clearing and submitting shows errors and focuses the first invalid control");

  await page.getByLabel(/How many emails/).fill("abc");
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  assert.ok(await page.locator('[data-pane=detail]').getByText("Enter a number, for example 5.").isVisible());
  // Suggestion button appears only while value differs, and restores focus to the field.
  const sug = page.locator("p", { hasText: "Suggestion:" }).first();
  assert.match(await sug.textContent(), /Test invoices\.xlsx/);
  await sug.getByRole("button", { name: "Use the suggestion" }).click();
  assert.equal(await page.getByLabel(/Which Excel file/).inputValue(), "Test invoices.xlsx");
  await until(
    () => page.evaluate(() => document.activeElement === document.querySelector("form input[type='text']")),
    "focus stays on field after Use the suggestion",
    2000,
  );
  assert.equal(await page.getByRole("button", { name: "Use the suggestion" }).count(), 2);
  await fillAll(page);
  await page.getByLabel(/Which Excel file/).fill("Test invoices.xlsx");
  await shot(page, "happy-4-questions-filled");
  await page.getByRole("button", { name: "Confirm and continue" }).dblclick();
  await until(() => be.state.answerPosts >= 1, "answers sent");
  await sleep(500);
  assert.equal(be.state.answerPosts, 1, "double click sent twice");
  const sent = be.state.posts.find((p) => p.path.endsWith("/answers")).body;
  assert.deepEqual(sent.answers, [
    { questionId: "q1", value: "Test invoices.xlsx" },
    { questionId: "q2", value: 5 },
    { questionId: "q3", value: true },
    { questionId: "q4", value: "Invoices" },
  ]);
  assert.equal(sent.revision, 2);
  step("Use the suggestion restores value and keeps focus; answers are typed correctly; double click sends once");

  await expectTitle(page, "Your workflow is ready to try");
  await expectFocusOnTitle(page);
  const order = await page.evaluate(() => {
    const p = [...document.querySelectorAll("p")].find((x) => x.textContent.includes("does not send email"));
    const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "Try it");
    return !!p && !!b && !!(p.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
  });
  assert.ok(order, "the sentence must come before Try it");
  assert.ok(
    await page.locator('[data-pane=detail]').getByText("This reads up to 5 emails and adds rows to your test Excel file. It does not send email or change your inbox.").isVisible(),
  );
  await shot(page, "happy-5-ready");
  // Polling stops when nothing is running.
  const g0 = be.state.gets;
  await sleep(4500);
  assert.equal(be.state.gets, g0, "polling continued while ready");
  step("ready: plain sentence before Try it; no polling");

  await page.getByRole("button", { name: "Try it", exact: true }).dblclick();
  await expectTitle(page, "Trying your workflow");
  assert.equal(be.state.trialPosts, 1, "double click started two trials");
  assert.deepEqual(be.state.posts.find((p) => p.path.endsWith("/trial")).body.confirmed, true);
  await shot(page, "happy-6-testing");
  // Hidden page: no polling.
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
  });
  const g1 = be.state.gets;
  await sleep(4400);
  assert.equal(be.state.gets, g1, "polling continued on a hidden page");
  await page.evaluate(() => {
    delete document.hidden;
    document.dispatchEvent(new Event("visibilitychange"));
  });
  step("trial starts once, confirmation is the click, no polling while the page is hidden");

  await expectTitle(page, "The test finished");
  await expectFocusOnTitle(page);
  const results = await page.locator("ol li[data-status]").allTextContents();
  assert.equal(results.length, 3);
  for (const text of results) assert.match(text, /Worked|Failed|Skipped/);
  assert.equal(await page.locator('[data-pane=detail]').getByText(/Sends email|Writes to Excel/).count(), 0, "no effect pill may sit beside a test result");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Rows added to your test file:").isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("All steps worked on your test file.").isVisible());
  await noJargon(page);
  await shot(page, "happy-7-tested");
  step("tested: result per step, number of rows, message");

  await page.getByRole("button", { name: "Approve", exact: true }).dblclick();
  await expectTitle(page, "Approved");
  assert.ok(await page.locator('[data-pane=detail]').getByText("It runs only when you press Run now, or every day if you switch that on below.").isVisible());
  assert.equal(await page.locator('[data-pane=detail]').getByText(/It is not switched on yet/i).count(), 0);
  assert.equal(await page.locator('[data-pane=detail]').getByText(/until you switch it on/i).count(), 0);
  assert.equal(be.state.posts.filter((p) => p.path.endsWith("/decision")).length, 1);
  await shot(page, "happy-8-approved");
  const tab = (name) => page.getByRole("button", { name, exact: false }).and(page.locator("nav button"));
  await tab("Steps").click();
  assert.equal(await page.locator("section ol li").count(), 3);
  await tab("Questions").click();
  await page.locator("[data-pane=detail]").getByText("Test invoices.xlsx").waitFor();
  await tab("Ready").click();
  await page.getByRole("heading", { name: "Run it" }).waitFor();
  step("the four tabs go back and forth, and keep the answers that were sent");
  step("approve shows Approved title and updated schedule/manual text");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function invalid(browser, be) {
  console.log("invalid answer and correction");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-invalid`);
  await expectTitle(page, "Check these before you try it");
  await fillAll(page);
  await page.getByLabel(/Which Excel file/).fill("");
  await page.getByLabel(/Which Excel file/).fill("Wrong name");
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await expectTitle(page, "Working out your workflow");
  await expectTitle(page, "Check these before you try it");
  await until(async () => (await page.getByRole("alert").count()) > 0, "invalid answer message");
  assert.match(await page.getByRole("alert").first().textContent(), /could not use one of your answers/);
  assert.equal(await page.getByLabel(/Which Excel file/).inputValue(), "Wrong name");
  assert.equal(await page.getByLabel(/How many emails/).inputValue(), "5");
  assert.ok(await page.getByRole("radio", { name: "Yes" }).isChecked());
  assert.equal(await page.getByLabel(/Which inbox folder/).inputValue(), "Invoices");
  await shot(page, "invalid-1-answer-refused");
  step("invalid_answer: message shown, every entered value kept and not overwritten by suggestion");
  await page.getByLabel(/Which Excel file/).fill("Right name.xlsx");
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await expectTitle(page, "Your workflow is ready to try");
  assert.equal(be.state.posts.filter((p) => p.path.includes("/answers") && p.body.answers.some((a) => a.value === "Right name.xlsx")).length, 1);
  step("correction is accepted");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function conflict(browser, be) {
  console.log("409");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-409`);
  await expectTitle(page, "Your workflow is ready to try");
  await page.getByRole("button", { name: "Try it", exact: true }).click();
  await until(async () => (await page.getByRole("alert").count()) > 0, "conflict notice");
  assert.match(await page.getByRole("alert").first().textContent(), /changed in the meantime/);
  assert.ok(await page.locator('[data-pane=detail]').getByText("updated in another window").isVisible(), "latest draft not loaded");
  assert.ok(await page.getByRole("button", { name: "Try it", exact: true }).isEnabled());
  await shot(page, "conflict-1-changed");
  step("409: latest draft loaded, plain notice, button usable again");
  await page.getByRole("button", { name: "Try it", exact: true }).click();
  await expectTitle(page, "Trying your workflow");
  await expectTitle(page, "The test finished");
  step("retry after 409 works with the new revision");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function failedTrial(browser, be) {
  console.log("failed trial");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-failtrial`);
  await expectTitle(page, "Your workflow is ready to try");
  const marked = await page.locator("section ol li").allTextContents();
  assert.match(marked[3], /Sends email/);
  await shot(page, "failtrial-1-ready-with-send");
  step("a step that sends email is marked in words");
  await page.getByRole("button", { name: "Try it", exact: true }).click();
  await expectTitle(page, "The test did not work");
  await expectFocusOnTitle(page);
  assert.equal(await page.getByRole("button", { name: "Approve", exact: true }).count(), 0, "Approve must not exist after a failed trial");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Approving is only possible after a test that worked.").isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("The trial stopped at step 2. Nothing was added.").isVisible());
  assert.ok(await page.getByRole("button", { name: "Try again" }).first().isEnabled());
  await shot(page, "failtrial-2-tested-failed");
  step("failed trial: honest result, no Approve, Try again and Reject offered");
  await page.getByRole("button", { name: "Reject" }).click();
  await expectTitle(page, "Rejected");
  await shot(page, "failtrial-3-rejected");
  step("rejected state offers a way on");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function failedDraft(browser, be) {
  console.log("failed draft and start again");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-fail`);
  await expectTitle(page, "This didn't work");
  assert.ok(await page.getByRole("button", { name: "Start again" }).isVisible());
  await shot(page, "failed-1");
  await page.getByRole("button", { name: "Start again" }).click();
  await until(() => be.state.creates["rec-fail"] === 2, "a new draft after Start again");
  step("failed state: Start again creates a fresh draft");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function edgeStates(browser, be) {
  console.log("loading, empty, not found, refused");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new`);
  await expectTitle(page, "No recording selected");
  await shot(page, "empty-1-no-recording");
  step("empty: no recording selected, way back to library");

  await page.goto(`${WEB}/drafts/new?recording=rec-unknown`);
  await expectTitle(page, "We can't find that recording");
  await shot(page, "notfound-1-recording");
  await page.goto(`${WEB}/drafts/new?recording=rec-forbidden`);
  await expectTitle(page, "This recording isn't approved for TeachOnce to use");
  await shot(page, "forbidden-1-recording");
  await page.goto(`${WEB}/drafts/nothing-here`);
  await expectTitle(page, "We can't find this workflow");
  await shot(page, "notfound-2-draft");
  assert.ok(await page.getByRole("button", { name: "Go to library" }).isVisible());
  step("not found and not approved states each have a way on");

  await page.goto(`${WEB}/drafts/new?recording=rec-slow`);
  await expectTitle(page, "Loading your workflow");
  await shot(page, "loading-1");
  step("loading state");
  await expectTitle(page, "Working out your workflow", 5000).catch(() => {});
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function reloadDuringDrafting(browser, be) {
  console.log("reload during drafting");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-reload`);
  await expectTitle(page, "Working out your workflow");
  const id = draftIdFromUrl(page);
  await page.reload();
  await expectTitle(page, "Working out your workflow");
  assert.equal(draftIdFromUrl(page), id);
  // Coming back through the original link in the same tab reuses the draft too.
  await page.goto(`${WEB}/drafts/new?recording=rec-reload`);
  await until(() => /\/drafts\/[^/]+$/.test(new URL(page.url()).pathname) && draftIdFromUrl(page) === id, "same draft again");
  await page.goBack().catch(() => {});
  await page.goForward().catch(() => {});
  await sleep(500);
  assert.equal(be.state.creates["rec-reload"], 1, "a second draft was created");
  step("reload, same link again and back/forward create no second draft");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function backEndDown(browser, be) {
  console.log("back end down");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-down`);
  await expectTitle(page, "Working out your workflow");
  await be.stop();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("We lost contact with TeachOnce").count()) > 0, "lost contact note", 8000);
  await shot(page, "down-1-lost-contact");
  step("back end disappears while drafting: calm note, polling carries on");
  await be.start();
  await expectTitle(page, "Check these before you try it", 12000);
  assert.equal(await page.locator('[data-pane=detail]').getByText("We lost contact with TeachOnce").count(), 0);
  step("back end comes back: note disappears and the draft moves on");

  await fillAll(page);
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await expectTitle(page, "Your workflow is ready to try");
  await be.stop();
  await page.reload();
  await expectTitle(page, "TeachOnce isn't responding");
  await expectFocusOnTitle(page);
  await shot(page, "down-2-unreachable");
  await be.start();
  await page.getByRole("button", { name: "Try again" }).click();
  await expectTitle(page, "Your workflow is ready to try");
  step("unreachable on load: Try again recovers");

  // An action while the server is gone says nothing was changed and stays usable.
  await be.stop();
  await page.getByRole("button", { name: "Try it", exact: true }).click();
  await until(async () => (await page.getByRole("alert").count()) > 0, "offline notice");
  assert.match(await page.getByRole("alert").first().textContent(), /can't tell if that worked/);
  await shot(page, "down-3-action-offline");
  await be.start();
  assert.ok(await page.getByRole("button", { name: "Try it", exact: true }).isEnabled());
  step("action while down: honest notice, button usable again");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function rejectFromReady(browser) {
  console.log("reject from ready");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-reject`);
  await expectTitle(page, "Your workflow is ready to try");
  await page.getByRole("button", { name: "Reject" }).click();
  await expectTitle(page, "Rejected");
  step("reject before any trial");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function typedAndNumbersAndFocus(browser, be) {
  console.log("typed select options, multi_select filter, ambiguous numbers, focus input not fieldset");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-typed`);
  await expectTitle(page, "Check these before you try it");

  // Point 1: multi_select suggestion keeps only options that exist in options ([1, 99] -> [1]).
  const checkboxes = page.locator('input[type="checkbox"]');
  assert.equal(await checkboxes.nth(0).isChecked(), true, "option 1 should be pre-checked");
  assert.equal(await checkboxes.nth(1).isChecked(), false);
  assert.equal(await checkboxes.nth(2).isChecked(), false);

  // Point 5: invalid multi_select focuses checkbox input, not fieldset.
  await checkboxes.nth(0).uncheck();
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Choose at least one.").count()) > 0, "multi_select error");
  await until(
    () =>
      page.evaluate(() => {
        const el = document.activeElement;
        return el !== null && el.tagName === "INPUT" && el.getAttribute("type") === "checkbox";
      }),
    "focus on checkbox input, not fieldset",
    3000,
  );
  // Restore multi_select suggestion via button and ensure focus stays on input.
  await page.getByRole("button", { name: "Use the suggestion" }).click();
  assert.equal(await checkboxes.nth(0).isChecked(), true);
  await until(
    () =>
      page.evaluate(() => {
        const el = document.activeElement;
        return el !== null && el.tagName === "INPUT" && el.getAttribute("type") === "checkbox";
      }),
    "focus stays on checkbox after Use the suggestion",
    2000,
  );
  step("multi_select filters suggestions to valid options; invalid submit focuses input not fieldset");

  // Point 6: ambiguous number "1,000" is refused; "2,5" and "2.5" are accepted.
  const num = page.getByLabel(/How many emails/);
  await num.fill("1,000");
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText(/thousands separators/i).count()) > 0, "ambiguous number error");
  await num.fill("2,5");
  await page.getByLabel(/Pick a priority level/).selectOption("3");
  await checkboxes.nth(2).check();
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await expectTitle(page, "Your workflow is ready to try");

  // Point 7: select and multi_select send original typed option values (numbers, not strings).
  const typedPost = be.state.posts.find((p) => p.path.endsWith("/answers") && p.body.answers.some((a) => a.questionId === "qsel"));
  assert.ok(typedPost, "typed answers POST not found");
  assert.deepEqual(typedPost.body.answers, [
    { questionId: "qb", value: true },
    { questionId: "qnum", value: 2.5 },
    { questionId: "qsel", value: 3 },
    { questionId: "qmul", value: [1, 3] },
  ]);
  step("ambiguous number refused (1,000), 2,5 valid; select answers preserve original option types");
  assert.deepEqual(problems, []);
  await ctx.close();
}

async function postReturnAndStaleGet(browser, be) {
  console.log("POST return applied immediately, stale GET ignored, polling while contact lost");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-postfail`);
  await expectTitle(page, "Your workflow is ready to try");
  const id = draftIdFromUrl(page);
  const d = be.drafts.get(id);

  // Trigger trial POST where the immediate follow-up GET fails.
  await page.getByRole("button", { name: "Try it", exact: true }).click();
  // Status updates immediately to testing from POST response; old "Try it" button must NOT return.
  await expectTitle(page, "Trying your workflow");
  assert.equal(await page.getByRole("button", { name: "Try it", exact: true }).count(), 0);
  await until(async () => (await page.locator('[data-pane=detail]').getByText("We lost contact with TeachOnce").count()) > 0, "lost contact banner");
  // Queue a stale GET with older revision (ready) — must NOT overwrite testing/newer revision.
  be.state.staleNextGet.set(id, {
    draftId: id, revision: d.revision - 1, status: "ready", goal: d.goal,
    steps: d.steps, questions: [], trialResult: null, error: null,
  });
  await page.getByRole("button", { name: "Try now" }).click();
  await sleep(300);
  assert.equal(await h1(page).first().textContent(), "Trying your workflow", "stale GET overwrote newer revision");
  // Polling continues and picks up the finished trial.
  await expectTitle(page, "The test finished", 10_000);
  // Decision returns the whole draft and updates immediately even when follow-up GET fails.
  be.state.failNextGet.add(id);
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("We lost contact with TeachOnce").count()) > 0, "lost contact after decision");
  // Wait for polling to continue even though status is "approved" (not drafting/testing) and clear the banner.
  await until(async () => (await page.locator('[data-pane=detail]').getByText("We lost contact with TeachOnce").count()) === 0, "polling cleared lost contact banner", 6000);
  step("POST status/revision applied immediately on failed follow-up GET; stale GET ignored; polling continues while contact is lost");

  await ctx.close();
  assert.deepEqual(problems, []);
}

async function testedErrorAndRetryFailed(browser, be) {
  console.log("draft.error in tested status and failed with canRetryTrial");
  const { ctx, page, problems } = await newPage(browser);

  // Point 4: draft.error shown in status "tested".
  await page.goto(`${WEB}/drafts/new?recording=rec-tested-err`);
  await expectTitle(page, "The test did not work");
  assert.ok(await page.locator('[data-pane=detail]').getByText("The test Excel file is not connected yet.").isVisible());
  await shot(page, "tested-error-1");
  step("tested status shows draft.error message");

  // Point 3: failed status with canRetryTrial: true shows error, Try again (starts trial) and Reject.
  await page.goto(`${WEB}/drafts/new?recording=rec-fail-retry`);
  await expectTitle(page, "This didn't work");
  assert.ok(await page.locator('[data-pane=detail]').getByText("The trial timed out. You can try again.").isVisible());
  assert.ok(await page.getByRole("button", { name: "Try again" }).isVisible());
  assert.ok(await page.getByRole("button", { name: "Reject" }).isVisible());
  assert.equal(await page.getByRole("button", { name: "Start again" }).count(), 0);
  await shot(page, "failed-retry-1");
  const t0 = be.state.trialPosts;
  await page.getByRole("button", { name: "Try again" }).click();
  await until(() => be.state.trialPosts === t0 + 1, "Try again started trial");
  await expectTitle(page, "Trying your workflow");
  await expectTitle(page, "The test finished");
  step("failed status with canRetryTrial true shows Try again (starts trial) and Reject");

  assert.deepEqual(problems, []);
  await ctx.close();
}

async function changeFlow(browser, be) {
  console.log("change workflow by message");
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-change-ready`);
  await expectTitle(page, "Your workflow is ready to try");
  const oldId = draftIdFromUrl(page);

  assert.ok(await page.getByRole("heading", { name: "Change something" }).isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("For example: only invoices from Acme, or leave out the subject column").isVisible());
  const box = page.getByLabel("What would you like to change?");
  assert.equal(await page.locator('[data-pane=detail]').getByText(/\/ 500$/).count(), 0, "counter should stay hidden well below limit");

  // Empty / whitespace text refused with clear message and focus on box.
  const c0 = be.state.changePosts;
  await box.fill("   ");
  await page.getByRole("button", { name: "Show me the change" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Write what you would like to change first.").count()) > 0, "empty change error");
  assert.equal(be.state.changePosts, c0);
  await until(
    () => page.evaluate(() => document.activeElement?.tagName === "TEXTAREA"),
    "focus on change textarea",
    3000,
  );

  // Counter appears near the limit and enforces 500 max.
  await box.fill("a".repeat(450));
  assert.ok(await page.locator('[data-pane=detail]').getByText("450 / 500").isVisible());
  await box.fill("a".repeat(520));
  assert.equal((await box.inputValue()).length, 500);
  assert.ok(await page.locator('[data-pane=detail]').getByText("500 / 500").isVisible());

  // Valid message: double click sends one request and navigates to new draft.
  await box.fill("Only invoices from Acme");
  await shot(page, "change-0-ready-with-box");
  await page.getByRole("button", { name: "Show me the change" }).dblclick();
  await until(() => {
    const id = draftIdFromUrl(page);
    return /\/drafts\/[^/]+$/.test(new URL(page.url()).pathname) && id !== oldId;
  }, "navigation to new change draft");
  await sleep(400);
  assert.equal(be.state.changePosts, c0 + 1, "double click sent change request twice");
  const newId = draftIdFromUrl(page);
  const remembered = await page.evaluate((id) => window.localStorage.getItem(`teachonce:recording-of:${id}`), newId);
  assert.equal(remembered, "rec-change-ready", "recording should be remembered for new draft");
  step("change section validates empty text, shows counter near 500, double click sends once, remembers recording");

  // While drafting a replacement: small link and banner are visible.
  if ((await h1(page).first().textContent()) === "Working out your workflow") {
    assert.ok(await page.getByRole("link", { name: "Back to your current workflow" }).isVisible());
    assert.ok(await page.locator('[data-pane=detail]').getByText("Your current workflow stays as it is until you approve this one.").isVisible());
    await shot(page, "change-1-drafting");
  }

  // needs_answers on replacement draft.
  await expectTitle(page, "Check this change");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Your current workflow stays as it is until you approve this one.").isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("Now: Test invoices.xlsx").isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("Now: 5").isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("Now: Yes").isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("Now: Inbox").isVisible());
  // Part A.2: "Now: ..." sits directly under the question label/legend, before the input/radio/select.
  const nowOrderOk = await page.evaluate(() => {
    const nows = [...document.querySelectorAll("p")].filter((p) => p.textContent.trim().startsWith("Now:"));
    if (nows.length !== 4) return false;
    return nows.every((p) => {
      const prev = p.previousElementSibling;
      const next = p.nextElementSibling;
      return !!prev && (prev.tagName === "LABEL" || prev.tagName === "LEGEND") && !!next;
    });
  });
  assert.ok(nowOrderOk, "Now: ... must appear directly under each question text, not above it");
  assert.equal(await page.getByLabel(/Which Excel file/).inputValue(), "Acme invoices.xlsx");
  await noJargon(page);
  await shot(page, "change-2-questions");

  // "Keep it as it was" rejects new draft and returns to old one.
  await page.getByRole("button", { name: "Keep it as it was" }).click();
  await until(() => draftIdFromUrl(page) === oldId, "return to old draft after Keep it as it was");
  await expectTitle(page, "Your workflow is ready to try");
  assert.equal(be.drafts.get(newId).status, "rejected");
  step("replacement needs_answers shows Check this change, Now: values, and Keep it as it was");

  // Second change -> confirm -> ready -> trial -> approve.
  await page.getByLabel("What would you like to change?").fill("Only invoices from Acme");
  await page.getByRole("button", { name: "Show me the change" }).click();
  await expectTitle(page, "Check this change");
  await page.getByRole("button", { name: "Confirm and continue" }).click();
  await expectTitle(page, "Your workflow is ready to try");
  await page.getByRole("link", { name: "Back to your current workflow" }).waitFor();
  assert.ok(await page.locator('[data-pane=detail]').getByText("Your current workflow stays as it is until you approve this one.").isVisible());
  await shot(page, "change-3-ready");

  await page.getByRole("button", { name: "Try it", exact: true }).click();
  await expectTitle(page, "The test finished");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Your current workflow stays as it is until you approve this one.").isVisible());
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expectTitle(page, "Approved");
  assert.equal(await page.locator('[data-pane=detail]').getByText("Your current workflow stays as it is until you approve this one.").count(), 0);
  await page.getByRole("link", { name: "View the previous version" }).waitFor();
  await until(async () => (await page.getByRole("heading", { name: "Run it" }).isVisible()) && (await page.getByRole("heading", { name: "Your accounts" }).isVisible()), "run sections on approved replacement");
  assert.ok(await page.getByRole("heading", { name: "Every day at" }).isVisible());
  assert.ok(await page.getByRole("heading", { name: "Last runs" }).isVisible());
  await shot(page, "change-4-approved");
  step("replacement draft shows back link, banner until approved, and run/schedule sections after approval");

  assert.deepEqual(problems, []);
  await ctx.close();
}

async function changeErrorsAndFailed(browser, be) {
  console.log("change 409, 422, failed, and approved entry");
  const { ctx, page, problems } = await newPage(browser);

  // 409 keeps message and loads latest draft.
  await page.goto(`${WEB}/drafts/new?recording=rec-change-409`);
  await expectTitle(page, "Your workflow is ready to try");
  await page.getByLabel("What would you like to change?").fill("Leave out the subject column");
  await page.getByRole("button", { name: "Show me the change" }).click();
  await until(async () => (await page.getByRole("alert").count()) > 0, "change 409 alert");
  assert.match(await page.getByRole("alert").first().textContent(), /changed in the meantime/);
  assert.ok(await page.locator('[data-pane=detail]').getByText("updated elsewhere").isVisible());
  assert.equal(await page.getByLabel("What would you like to change?").inputValue(), "Leave out the subject column");
  await shot(page, "change-5-409");
  step("change 409 reloads draft and keeps message text");

  // 422 keeps message and shows message-specific alert.
  await page.goto(`${WEB}/drafts/new?recording=rec-change-422`);
  await expectTitle(page, "Your workflow is ready to try");
  await page.getByLabel("What would you like to change?").fill("Make it magical");
  await page.getByRole("button", { name: "Show me the change" }).click();
  await until(async () => (await page.getByRole("alert").count()) > 0, "change 422 alert");
  assert.match(await page.getByRole("alert").first().textContent(), /could not use that message/);
  assert.equal(await page.getByLabel("What would you like to change?").inputValue(), "Make it magical");
  await shot(page, "change-6-422");
  step("change 422 shows plain message and keeps text");

  // Failed replacement draft shows error and "Back to your workflow", not "Start again".
  await page.goto(`${WEB}/drafts/new?recording=rec-change-fail`);
  await expectTitle(page, "The test finished");
  const oldId = draftIdFromUrl(page);
  assert.ok(await page.getByRole("heading", { name: "Change something" }).isVisible());
  await page.getByLabel("What would you like to change?").fill("Please fail-change this");
  await page.getByRole("button", { name: "Show me the change" }).click();
  await expectTitle(page, "This didn't work");
  assert.ok(await page.locator('[data-pane=detail]').getByText("We could not apply that change.").isVisible());
  assert.ok(await page.getByRole("button", { name: "Back to your workflow" }).isVisible());
  assert.equal(await page.getByRole("button", { name: "Start again" }).count(), 0);
  await noJargon(page);
  await shot(page, "change-7-failed");
  await page.getByRole("button", { name: "Back to your workflow" }).click();
  await until(() => draftIdFromUrl(page) === oldId, "back to old draft from failed change");
  step("failed replacement draft shows error and Back to your workflow, not Start again");

  // Approved draft also shows Change something.
  await page.goto(`${WEB}/drafts/new?recording=rec-change-approved`);
  await expectTitle(page, "Approved");
  assert.ok(await page.getByRole("heading", { name: "Change something" }).isVisible());
  step("approved draft shows Change something section");

  // Part A.1: Failed replacement draft with canRetryTrial true offers Try again (primary) next to Back to your workflow.
  await page.goto(`${WEB}/drafts/new?recording=rec-change-fail`);
  await expectTitle(page, "The test finished");
  const prevId = draftIdFromUrl(page);
  await page.getByLabel("What would you like to change?").fill("Please fail-change-retry this");
  await page.getByRole("button", { name: "Show me the change" }).click();
  await expectTitle(page, "This didn't work");
  const retryBtn = page.getByRole("button", { name: "Try again" });
  const backBtn = page.getByRole("button", { name: "Back to your workflow" });
  assert.ok(await retryBtn.isVisible());
  assert.ok(await backBtn.isVisible());
  assert.equal(await page.getByRole("button", { name: "Go to library" }).count(), 0);
  const t0 = be.state.trialPosts;
  await retryBtn.click();
  await until(() => be.state.trialPosts === t0 + 1, "Try again on failed replacement started trial");
  await expectTitle(page, "Trying your workflow");
  await expectTitle(page, "The test finished");
  assert.notEqual(draftIdFromUrl(page), prevId);
  step("failed replacement draft with canRetryTrial true offers Try again and Back to your workflow");

  assert.deepEqual(problems, []);
  await ctx.close();
}

async function runAndScheduleFlow(browser, be) {
  console.log("approved draft: run it, schedule, last runs, your accounts");
  be.state.failMode = {};
  be.state.connections = [
    { app: "gmail", status: "connected" },
    { app: "excel", status: "not_checked" },
  ];
  const { ctx, page, problems } = await newPage(browser);
  await page.goto(`${WEB}/drafts/new?recording=rec-run-ok`);
  await expectTitle(page, "Approved");

  // All four sections appear below the approved message.
  await until(async () => (await page.locator('[data-pane=detail]').getByText("No runs yet.").count()) > 0, "last runs empty state");
  assert.ok(await page.getByRole("heading", { name: "Run it" }).isVisible());
  assert.ok(await page.getByRole("heading", { name: "Every day at" }).isVisible());
  assert.ok(await page.getByRole("heading", { name: "Last runs" }).isVisible());
  assert.ok(await page.getByRole("heading", { name: "Your accounts" }).isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("This adds rows to your Excel file, marks the emails as handled and sends you a summary email.").isVisible());
  assert.ok(await page.locator('[data-pane=detail]').getByText("Runs only while TeachOnce is switched on on this computer.").isVisible());
  await page.locator('[data-pane=detail]').getByText("Worked in an earlier run").waitFor();
  assert.ok(await page.locator('[data-pane=detail]').getByText("Set up, not tried yet").isVisible());
  await noJargon(page);
  await shot(page, "run-1-approved-idle");
  /* The row's Run button asks before anything runs. */
  await page.getByRole("button", { name: /^Run Read/ }).first().click();
  await page.getByText("Run now for real?").waitFor();
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("button", { name: "Hide your workflows" }).click();
  await page.getByRole("button", { name: "Show your workflows" }).click();
  /* New workflow asks where the task starts. */
  await page.getByRole("button", { name: "New workflow", exact: true }).click();
  await page.getByRole("heading", { name: "Where does the task start?" }).waitFor();
  await shot(page, "start-picker");
  await page.getByRole("button", { name: "Cancel", exact: true }).click();

  // Schedule: off by default, toggle on, change time, save, shows Next run.
  const toggle = page.getByRole("switch");
  assert.equal(await toggle.isChecked(), false, "schedule switch should be off by default");
  const expectedTz = await page.evaluate(() => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  assert.ok(await page.locator('[data-pane=detail]').getByText(expectedTz).isVisible(), "browser timezone should be shown");
  await toggle.check();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Not saved yet").count()) > 0, "Not saved yet shown on edit");
  await page.locator('input[type="time"]').fill("08:30");
  await page.getByRole("button", { name: "Save" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Schedule saved.").count()) > 0, "schedule saved note");
  assert.equal(await page.locator('[data-pane=detail]').getByText("Not saved yet").count(), 0, "Not saved yet should hide after save");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Next run:").isVisible());
  assert.equal(be.state.schedulePuts, 1);

  // Changing time or switch hides old Next run and shows Not saved yet.
  await page.locator('input[type="time"]').fill("09:15");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Not saved yet").count()) > 0, "Not saved yet after time change");
  assert.equal(await page.locator('[data-pane=detail]').getByText("Next run:").count(), 0, "old Next run must hide while unsaved");
  await page.locator('input[type="time"]').fill("08:30");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Not saved yet").count()) === 0, "Not saved yet clears when reverted");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Next run:").isVisible(), "Next run returns when reverted to saved values");
  step("schedule starts off, shows browser timezone, saves and shows Next run, marks unsaved changes");

  // Run it: inline confirmation, focus management, Escape cancels.
  await page.getByRole("button", { name: "Run now" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Run now for real?").count()) > 0, "inline confirmation");
  await until(
    () => page.evaluate(() => document.activeElement?.textContent?.trim() === "Cancel"),
    "focus moved to Cancel in inline confirmation",
    3000,
  );
  await shot(page, "run-2-confirm");
  await page.keyboard.press("Escape");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Run now for real?").count()) === 0, "confirmation closed by Escape");
  await until(
    () => page.evaluate(() => document.activeElement?.textContent?.trim() === "Run now"),
    "focus returned to Run now after cancel",
    3000,
  );
  step("Run now opens inline confirmation with focus handling and Escape cancels");

  // Confirm and double click: only one POST, polls until done, updates Last runs.
  const r0 = be.state.runPosts;
  await page.getByRole("button", { name: "Run now" }).click();
  await page.getByRole("button", { name: "Yes, run it" }).dblclick();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Running your workflow now.").count()) > 0, "running state");
  assert.equal(be.state.runPosts, r0 + 1, "double click sent two run requests");
  await shot(page, "run-3-running");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Run finished: 4 emails added, 1 skipped.").count()) > 0, "run finished note", 10_000);
  await until(async () => (await page.locator('[data-pane=detail]').getByText(/4 emails added, 1 skipped/).count()) >= 2, "last runs updated with finished run", 6000);
  // Wait a moment and confirm the finished run never flips back to running.
  await sleep(300);
  assert.equal(await page.locator('[data-pane=detail]').getByText("Running your workflow now.").count(), 0, "finished run must not restart running state");
  assert.equal(await page.locator('section[aria-labelledby="run-it-h"] [class*="spinner"]').count(), 0, "spinner must be gone after run finishes");
  assert.ok(await page.getByRole("button", { name: "Run now" }).isEnabled(), "Run now must be enabled after run finishes");
  await noJargon(page);
  await shot(page, "run-4-done");
  step("double click sends one run request, polls while running, updates Last runs, spinner gone and Run now enabled");

  assert.deepEqual(problems, []);
  await ctx.close();
}

async function runErrorsAndIsolation(browser, be) {
  console.log("approved draft: 503, 404 hide, section error isolation, account statuses, failed run");
  const { ctx, page, problems } = await newPage(browser);

  // 503 run_not_configured: plain message, no code shown.
  be.state.failMode = { runPostStatus: 503, runPostCode: "run_not_configured" };
  be.state.connections = [
    { app: "gmail", status: "not_connected" },
    { app: "excel", status: "reconnect" },
  ];
  await page.goto(`${WEB}/drafts/new?recording=rec-run-ok`);
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Not set up").count()) > 0, "not connected status");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Sign in again").isVisible());
  assert.ok((await page.locator('[data-pane=detail]').getByText("Ask the person who set up TeachOnce to connect this account.").count()) >= 1);
  await shot(page, "run-8-accounts-states");

  await page.getByRole("button", { name: "Run now" }).click();
  await page.getByRole("button", { name: "Yes, run it" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Running is not set up on TeachOnce yet. Nothing was run.").count()) > 0, "503 plain message");
  assert.equal(await page.locator('[data-pane=detail]').getByText(/run_not_configured/i).count(), 0, "error code must not be shown");
  await shot(page, "run-5-503");
  step("503 run_not_configured shows plain not-set-up message without code; accounts show Not connected and Sign in again");

  // Other 503 on run start and schedule save shows storage message.
  be.state.failMode = { runPostStatus: 503, runPostCode: "storage_unavailable", schedulePutStatus: 503, schedulePutCode: "storage_unavailable" };
  await page.getByRole("button", { name: "Run now" }).click();
  await page.getByRole("button", { name: "Yes, run it" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("TeachOnce cannot reach its storage right now. Please try again in a moment.").count()) >= 1, "503 storage message on run");
  await page.getByRole("button", { name: "Save" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("TeachOnce cannot reach its storage right now. Please try again in a moment.").count()) >= 2, "503 storage message on schedule");
  step("other 503 on run start and schedule save shows storage message");

  // 404 on schedule & connections hides those sections quietly while Run it and Last runs stay.
  be.state.failMode = { scheduleGetStatus: 404, connectionsStatus: 404 };
  await page.reload();
  await expectTitle(page, "Approved");
  await until(async () => (await page.getByRole("heading", { name: "Last runs" }).isVisible()), "last runs visible with 404s");
  await sleep(300);
  assert.equal(await page.getByRole("heading", { name: "Every day at" }).count(), 0, "404 schedule should be hidden");
  assert.equal(await page.getByRole("heading", { name: "Your accounts" }).count(), 0, "404 connections should be hidden");
  assert.ok(await page.getByRole("heading", { name: "Run it" }).isVisible());
  await shot(page, "run-6-404-hidden");
  step("404 hides schedule and accounts sections quietly without hiding others");

  // 500 on runs list isolates error to Last runs only.
  be.state.failMode = { runsListStatus: 500 };
  be.state.connections = [
    { app: "gmail", status: "connected" },
    { app: "excel", status: "connected" },
  ];
  await page.reload();
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Could not load past runs right now.").count()) > 0, "last runs error state");
  assert.ok(await page.getByRole("heading", { name: "Every day at" }).isVisible());
  assert.ok(await page.getByRole("heading", { name: "Your accounts" }).isVisible());
  await shot(page, "run-7-section-error");
  step("error in Last runs stays isolated and other sections still render");

  // Failed run shows plain error message in Run it and Last runs.
  be.state.failMode = {};
  await page.goto(`${WEB}/drafts/new?recording=rec-run-fail`);
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("No runs yet.").count()) > 0, "empty runs on rec-run-fail");
  await page.getByRole("button", { name: "Run now" }).click();
  await page.getByRole("button", { name: "Yes, run it" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Could not write to your Excel file.").count()) >= 1, "failed run message", 10_000);
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Could not write to your Excel file.").count()) >= 2, "failed run in Last runs", 6000);
  await noJargon(page);
  step("failed run shows plain error message in Run it and Last runs");

  // run_outcome_unknown / needsReview flow: blocks next run, persists on reload, 409 message, acknowledge unblocks.
  be.state.failMode = {};
  await page.goto(`${WEB}/drafts/new?recording=rec-run-unknown`);
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("No runs yet.").count()) > 0, "empty runs on rec-run-unknown");
  await page.getByRole("button", { name: "Run now" }).click();
  await page.getByRole("button", { name: "Yes, run it" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Rows may already be in your file. Please check it first.").count()) > 0, "outcome unknown warning", 10_000);
  assert.ok((await page.locator('[data-pane=detail]').getByText("We could not tell if the last run finished.").count()) >= 1);
  assert.equal(await page.locator('[data-pane=detail]').getByText(/0 emails added/i).count(), 0, "never show 0 emails added when counts is null");
  assert.equal(await page.getByRole("button", { name: "Run now" }).count(), 0, "Run now must be blocked during review");
  assert.ok(await page.getByRole("button", { name: "I checked my file, allow the next run" }).isVisible());

  // Reload: still blocked from runs list needsReview: true.
  await page.reload();
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Rows may already be in your file. Please check it first.").count()) > 0, "outcome unknown persists after reload");
  assert.equal(await page.locator('[data-pane=detail]').getByText(/0 emails added/i).count(), 0, "never show 0 emails added after reload");
  assert.equal(await page.getByRole("button", { name: "Run now" }).count(), 0, "Run now stays blocked after reload");

  // Acknowledge 409 shows calm waiting message.
  be.state.failMode = { ackStatus: 409 };
  await page.getByRole("button", { name: "I checked my file, allow the next run" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("TeachOnce is still making sure the last run has stopped. Try again in a few minutes.").count()) > 0, "acknowledge 409 message");

  // Acknowledge 200 clears block and Run now works again.
  be.state.failMode = {};
  await page.getByRole("button", { name: "I checked my file, allow the next run" }).click();
  await until(async () => (await page.getByRole("button", { name: "Run now" }).count()) > 0, "Run now returns after acknowledge");
  assert.ok(await page.getByRole("button", { name: "Run now" }).isEnabled());
  assert.equal(await page.locator('[data-pane=detail]').getByText("Rows may already be in your file. Please check it first.").count(), 0);
  await noJargon(page);
  step("run_outcome_unknown blocks next run, persists on reload, handles 409, never shows 0 emails added, and unblocks after acknowledge");

  assert.deepEqual(problems, []);
  await ctx.close();
}

/* ------------------------------------------------------------------ */

async function replacedAndSwitchRecovery(browser, be) {
  console.log("replaced status, unfinished switch, 503 approve, 409 another change approved");
  be.state.failMode = {};
  const { ctx, page, problems } = await newPage(browser);

  const seed = (d) => {
    be.drafts.set(d.draftId, {
      questions: [],
      trialResult: null,
      error: null,
      replacesDraftId: null,
      replacedByDraftId: null,
      attempts: 0,
      first409: false,
      ...d,
    });
    return d.draftId;
  };

  // 1. Replaced draft: title, text, primary button to newer version, steps readable, no controls, no polling.
  const newerId = seed({
    draftId: "dnewer1a2b3c",
    recordingId: "rec-switch",
    revision: 3,
    status: "approved",
    goal: "Read Acme invoice emails and list them in Excel.",
    steps: STEPS,
    trialResult: TRIAL_OK,
  });
  const replacedId = seed({
    draftId: "dreplaced1a2",
    recordingId: "rec-switch",
    revision: 4,
    status: "replaced",
    goal: "Read invoice emails and list them in Excel.",
    steps: STEPS,
    trialResult: TRIAL_OK,
    replacedByDraftId: newerId,
  });

  await page.goto(`${WEB}/drafts/${replacedId}`);
  await expectTitle(page, "Replaced by a newer version");
  assert.ok(await page.locator('[data-pane=detail]').getByText("This version no longer runs. Your newer version took over.").isVisible());
  const openBtn = page.getByRole("button", { name: "Open the newer version" });
  assert.ok(await openBtn.isVisible());
  assert.equal((await page.locator("section ol li").allTextContents()).length, 3, "steps must stay readable");
  assert.equal(await page.getByRole("heading", { name: "Run it" }).count(), 0);
  assert.equal(await page.getByRole("heading", { name: "Every day at" }).count(), 0);
  assert.equal(await page.getByRole("heading", { name: "Change something" }).count(), 0);
  assert.equal(await page.getByRole("button", { name: "Try it" }).count(), 0);
  assert.equal(await page.getByRole("button", { name: "Approve", exact: true }).count(), 0);
  assert.equal(await page.getByRole("button", { name: "Reject" }).count(), 0);
  const g0 = be.state.gets;
  await sleep(4500);
  assert.equal(be.state.gets, g0, "replaced draft must not poll");
  await noJargon(page);
  await shot(page, "replaced-1");
  await openBtn.click();
  await until(() => draftIdFromUrl(page) === newerId, "navigate to newer draft");
  await expectTitle(page, "Approved");
  step("replaced status shows title, text, readable steps, no controls, no polling, and Open the newer version navigates");

  // 2a. Approved draft with replacesDraftId where old draft is still approved.
  const oldStillApproved = seed({
    draftId: "doldappr1a2b",
    recordingId: "rec-switch",
    revision: 3,
    status: "approved",
    goal: "Old workflow.",
    steps: STEPS,
    trialResult: TRIAL_OK,
  });
  const newUnfinished = seed({
    draftId: "dnewunfin1a2",
    recordingId: "rec-switch",
    revision: 4,
    status: "approved",
    goal: "New workflow.",
    steps: STEPS,
    trialResult: TRIAL_OK,
    replacesDraftId: oldStillApproved,
  });

  await page.goto(`${WEB}/drafts/${newUnfinished}`);
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Almost done. Your old version is still switched on.").count()) > 0, "unfinished switch banner");
  assert.ok(await page.getByRole("button", { name: "Finish switching" }).isVisible());
  assert.equal(be.state.getsByDraft.get(oldStillApproved), 1, "old draft must be loaded once");
  // Banner must appear above everything else (before goal/steps/cards).
  const bannerIsFirst = await page.evaluate(() => {
    const alert = [...document.querySelectorAll('[role="alert"]')].find((el) =>
      el.textContent.includes("Almost done. Your old version is still switched on."),
    );
    const goal = [...document.querySelectorAll("p")].find((el) => el.textContent.includes("What it does"));
    return !!alert && !!goal && !!(alert.compareDocumentPosition(goal) & Node.DOCUMENT_POSITION_FOLLOWING);
  });
  assert.ok(bannerIsFirst, "unfinished switch banner must appear above everything else");
  assert.equal(await page.getByRole("heading", { name: "Run it" }).count(), 0, "Run it must be hidden while switching is unfinished");
  assert.equal(await page.getByRole("heading", { name: "Every day at" }).count(), 0, "schedule must be hidden while switching is unfinished");
  await noJargon(page);
  await shot(page, "switch-1-unfinished");

  const decBefore = be.state.posts.filter((p) => p.path === `/api/v1/drafts/${newUnfinished}/decision`).length;
  await page.getByRole("button", { name: "Finish switching" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Almost done. Your old version is still switched on.").count()) === 0, "unfinished banner cleared after 200");
  const decAfter = be.state.posts.filter((p) => p.path === `/api/v1/drafts/${newUnfinished}/decision`);
  assert.equal(decAfter.length, decBefore + 1);
  assert.deepEqual(decAfter.at(-1).body, { revision: 4, decision: "approve" });
  await until(async () => (await page.getByRole("heading", { name: "Run it" }).isVisible()) && (await page.getByRole("heading", { name: "Every day at" }).isVisible()), "Run it and schedule return after Finish switching");
  step("unfinished switch loads old draft once, shows banner above everything, hides Run it & schedule, Finish switching posts approve and restores controls");

  // 2b. Old draft returns 404 -> show nothing.
  const newOld404 = seed({
    draftId: "dnewold404aa",
    recordingId: "rec-switch",
    revision: 4,
    status: "approved",
    goal: "New workflow with missing old draft.",
    steps: STEPS,
    trialResult: TRIAL_OK,
    replacesDraftId: "dmissing404a",
  });
  await page.goto(`${WEB}/drafts/${newOld404}`);
  await expectTitle(page, "Approved");
  await until(async () => (await page.getByRole("heading", { name: "Run it" }).isVisible()), "Run it visible when old draft is 404");
  await sleep(300);
  assert.equal(await page.locator('[data-pane=detail]').getByText("Almost done. Your old version is still switched on.").count(), 0);
  assert.equal(await page.getByRole("button", { name: "Finish switching" }).count(), 0);
  step("approved draft whose old draft is 404 shows nothing extra");

  // 2c. Old draft has another status (replaced) -> show nothing.
  const newOldReplaced = seed({
    draftId: "dnewoldrep11",
    recordingId: "rec-switch",
    revision: 4,
    status: "approved",
    goal: "New workflow with already replaced old draft.",
    steps: STEPS,
    trialResult: TRIAL_OK,
    replacesDraftId: replacedId,
  });
  await page.goto(`${WEB}/drafts/${newOldReplaced}`);
  await expectTitle(page, "Approved");
  await until(async () => (await page.getByRole("heading", { name: "Run it" }).isVisible()), "Run it visible when old draft is replaced");
  await sleep(300);
  assert.equal(await page.locator('[data-pane=detail]').getByText("Almost done. Your old version is still switched on.").count(), 0);
  assert.equal(await page.getByRole("button", { name: "Finish switching" }).count(), 0);
  step("approved draft whose old draft is already replaced shows nothing extra");

  // 2d. Old draft load fails with 500 -> do not claim anything, offer nothing, keep page usable.
  const old500 = seed({
    draftId: "dold500err11",
    recordingId: "rec-switch",
    revision: 3,
    status: "approved",
    goal: "Old workflow failing load.",
    steps: STEPS,
    trialResult: TRIAL_OK,
  });
  be.state.getStatusOverride.set(old500, 500);
  const newOld500 = seed({
    draftId: "dnewold50011",
    recordingId: "rec-switch",
    revision: 4,
    status: "approved",
    goal: "New workflow with 500 on old draft.",
    steps: STEPS,
    trialResult: TRIAL_OK,
    replacesDraftId: old500,
  });
  await page.goto(`${WEB}/drafts/${newOld500}`);
  await expectTitle(page, "Approved");
  await until(async () => (await page.getByRole("heading", { name: "Run it" }).isVisible()), "page stays usable when old draft load returns 500");
  await sleep(300);
  assert.equal(await page.locator('[data-pane=detail]').getByText("Almost done. Your old version is still switched on.").count(), 0);
  assert.equal(await page.getByRole("button", { name: "Finish switching" }).count(), 0);
  be.state.getStatusOverride.delete(old500);
  step("old draft 500 error claims nothing, offers nothing, keeps page usable");

  // 3. Approving answers 503 after setting status to approved -> reload shows point 2 instead of generic error.
  const old503 = seed({
    draftId: "dold503apprv",
    recordingId: "rec-switch",
    revision: 3,
    status: "approved",
    goal: "Old workflow for 503 approve.",
    steps: STEPS,
    trialResult: TRIAL_OK,
  });
  const tested503 = seed({
    draftId: "dtested503aa",
    recordingId: "rec-switch",
    revision: 2,
    status: "tested",
    goal: "New workflow for 503 approve.",
    steps: STEPS,
    trialResult: TRIAL_OK,
    replacesDraftId: old503,
  });
  be.state.decisionMode.set(tested503, "503_after_approve");
  await page.goto(`${WEB}/drafts/${tested503}`);
  await expectTitle(page, "The test finished");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expectTitle(page, "Approved");
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Almost done. Your old version is still switched on.").count()) > 0, "503 approve reloaded into unfinished switch state");
  assert.equal(await page.locator('[data-pane=detail]').getByText("Something went wrong on our side").count(), 0, "generic error must not be shown");
  assert.equal(await page.getByRole("heading", { name: "Run it" }).count(), 0);
  assert.equal(await page.getByRole("heading", { name: "Every day at" }).count(), 0);
  await page.getByRole("button", { name: "Finish switching" }).click();
  await until(async () => (await page.locator('[data-pane=detail]').getByText("Almost done. Your old version is still switched on.").count()) === 0, "Finish switching after 503 clears banner");
  await until(async () => (await page.getByRole("heading", { name: "Run it" }).isVisible()), "Run it visible after Finish switching");
  step("approve 503 reloads draft and shows unfinished switch state instead of generic error");

  // 4. 409 with detail "Another change was approved in the meantime." -> specific message, draft stays open.
  const tested409 = seed({
    draftId: "dtested409aa",
    recordingId: "rec-switch",
    revision: 2,
    status: "tested",
    goal: "Competing change workflow.",
    steps: STEPS,
    trialResult: TRIAL_OK,
    replacesDraftId: old503,
  });
  be.state.decisionMode.set(tested409, "409_other_approved");
  await page.goto(`${WEB}/drafts/${tested409}`);
  await expectTitle(page, "The test finished");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await until(async () => (await page.getByRole("alert").count()) > 0, "409 other approved alert");
  assert.match(
    await page.getByRole("alert").first().textContent(),
    /Another change was approved in the meantime\. This one was not switched on\./,
  );
  assert.equal((await page.locator("section ol li").allTextContents()).length, 3, "draft must stay open for reading");
  assert.ok(await page.locator('[data-pane=detail]').getByText("Competing change workflow.").isVisible());
  await noJargon(page);
  await shot(page, "switch-2-409-other-approved");
  step("409 'Another change was approved in the meantime.' shows plain message and keeps draft open");

  assert.deepEqual(problems, []);
  await ctx.close();
}

async function main() {
  const be = makeBackend();
  await be.start();
  const web = startDashboard();
  let browser;
  let failure;
  try {
    await until(() => fetch(WEB).then((r) => r.ok).catch(() => false), "dashboard to start", 40_000);
    browser = await chromium.launch(
      process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : { channel: "chromium" },
    );
    await libraryLanding(browser, be);
    await twoTabs(browser, be);
    await happy(browser, be);
    await invalid(browser, be);
    await typedAndNumbersAndFocus(browser, be);
    await postReturnAndStaleGet(browser, be);
    await testedErrorAndRetryFailed(browser, be);
    await changeFlow(browser, be);
    await changeErrorsAndFailed(browser, be);
    await runAndScheduleFlow(browser, be);
    await runErrorsAndIsolation(browser, be);
    await replacedAndSwitchRecovery(browser, be);
    await conflict(browser, be);
    await failedTrial(browser, be);
    await failedDraft(browser, be);
    await edgeStates(browser, be);
    await reloadDuringDrafting(browser, be);
    await rejectFromReady(browser);
    await backEndDown(browser, be);
  } catch (e) {
    failure = e;
  } finally {
    await browser?.close().catch(() => {});
    web.child.kill();
    await be.stop().catch(() => {});
  }
  if (failure) {
    console.error("\nFAILED:", failure.stack ?? failure);
    console.error("\nvite output tail:\n" + web.output().slice(-800));
    process.exit(1);
  }
  console.log(`\nPASSED: ${results.length} checks. Screenshots: ${SHOTS}`);
}

main();
