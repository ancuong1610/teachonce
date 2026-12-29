#!/usr/bin/env node
/**
 * Isolated synthetic QA harness for issue #96 (reconnect UI baseline).
 * Uses root Playwright devDependency via createRequire; no absolute personal paths.
 * Strictly GET-only synthetic /api/v1 fixtures; blocks service workers, external
 * traffic, and other loopback ports. Never clicks Run/Try/Turn on/schedule/send.
 */

import { mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const repoRoot = resolve(__dirname, "../..");
const require = createRequire(join(repoRoot, "package.json"));
const { chromium } = require("playwright");

const DEFAULT_DASHBOARD = "http://127.0.0.1:5173";
const DEFAULT_LOG_DIR = resolve(repoRoot, "../recorder-qa");

function parseArgs(argv) {
  let dashboardUrl = DEFAULT_DASHBOARD;
  let logDir = DEFAULT_LOG_DIR;
  let requireReconnectUi = false;
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--require-reconnect-ui") requireReconnectUi = true;
    else if (a === "--url" && argv[i + 1]) dashboardUrl = argv[++i];
    else if (a === "--log-dir" && argv[i + 1]) logDir = resolve(argv[++i]);
    else if (a === "--help" || a === "-h") {
      console.log(
        "Usage: node backend/scripts/qa-reconnect-ui.mjs [--url http://127.0.0.1:5173] [--log-dir ../recorder-qa] [--require-reconnect-ui]",
      );
      process.exit(0);
    }
  }
  return { dashboardUrl, logDir, requireReconnectUi };
}

function validateLoopbackHttpUrl(raw) {
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    throw new Error(`Invalid dashboard URL: ${raw}`);
  }
  if (parsed.protocol !== "http:") {
    throw new Error(`Dashboard URL must use http: scheme (got ${parsed.protocol})`);
  }
  const host = parsed.hostname.toLowerCase();
  const isLoopback = host === "127.0.0.1" || host === "localhost" || host === "::1" || host === "[::1]";
  if (!isLoopback) {
    throw new Error(`Dashboard URL must be loopback only (got ${parsed.hostname})`);
  }
  return parsed.origin;
}

function buildCases() {
  const nowIso = new Date().toISOString();
  const baseSteps = [
    { id: "s1", label: "Read invoice emails", effect: "read", app: "gmail" },
    { id: "s2", label: "Add rows to Google Sheet", effect: "write", app: "sheets" },
    { id: "s3", label: "Send summary email", effect: "send", app: "gmail" },
  ];

  const makeDraft = (draftId, goal) => ({
    draftId,
    revision: 1,
    status: "approved",
    goal,
    steps: baseSteps,
    questions: [],
    trialResult: {
      status: "succeeded",
      finishedAt: nowIso,
      rowsWritten: 1,
      message: "Test finished.",
      steps: baseSteps.map((s) => ({ id: s.id, status: "succeeded", summary: "OK" })),
    },
    error: null,
  });

  const makeListItem = (draft) => ({
    draftId: draft.draftId,
    revision: draft.revision,
    status: draft.status,
    goal: draft.goal,
    steps: draft.steps,
    trialResult: { status: "succeeded" },
    createdAt: nowIso,
  });

  return [
    {
      id: "case-1-gmail-reconnect",
      description: "Approved draft; succeeded receipt written:1, summaryEmail:not_sent, hint:gmail / current Gmail reconnect",
      draft: makeDraft("qa-draft-gmail", "QA synthetic workflow (Gmail reconnect)"),
      connections: [
        { app: "gmail", status: "connected", grantStatus: "reconnect", account: "qa-user@example.invalid" },
        { app: "sheets", status: "connected", grantStatus: "granted", account: "qa-user@example.invalid" },
        { app: "excel", status: "not_connected" },
      ],
      runs: [
        {
          runId: "qa-run-1",
          draftId: "qa-draft-gmail",
          trigger: "manual",
          status: "succeeded",
          startedAt: nowIso,
          finishedAt: nowIso,
          counts: { found: 1, written: 1, skipped: 0 },
          error: null,
          summaryEmail: "not_sent",
          reconnectApp: "gmail",
        },
      ],
      expect: {
        lastRunPattern: /1 email added/i,
        needsReview: false,
      },
      makeListItem,
    },
    {
      id: "case-2-sheets-reconnect-held",
      description: "Failed unknown needsReview:true with one held synthetic email, hint:Sheets / current Sheets reconnect",
      draft: makeDraft("qa-draft-sheets", "QA synthetic workflow (Sheets reconnect)"),
      connections: [
        { app: "gmail", status: "connected", grantStatus: "granted", account: "qa-user@example.invalid" },
        { app: "sheets", status: "connected", grantStatus: "reconnect", account: "qa-user@example.invalid" },
        { app: "excel", status: "not_connected" },
      ],
      runs: [
        {
          runId: "qa-run-2",
          draftId: "qa-draft-sheets",
          trigger: "manual",
          status: "failed",
          startedAt: nowIso,
          finishedAt: nowIso,
          counts: { found: 1, written: 0, skipped: 1 },
          needsReview: true,
          error: {
            code: "run_outcome_unknown",
            message: "We could not tell if this run finished.",
          },
          summaryEmail: "not_sent",
          held: [{ sender: "qa-sender@example.invalid", subject: "Synthetic invoice #1" }],
          notDone: 0,
          reconnectApp: "sheets",
        },
      ],
      expect: {
        lastRunPattern: /We could not tell if this run finished/i,
        needsReview: true,
      },
      makeListItem,
    },
    {
      id: "case-3-historical-hint-current-granted",
      description: "Historical reconnect hint with current Gmail & Sheets granted",
      draft: makeDraft("qa-draft-granted", "QA synthetic workflow (historical hint, current granted)"),
      connections: [
        { app: "gmail", status: "connected", grantStatus: "granted", account: "qa-user@example.invalid" },
        { app: "sheets", status: "connected", grantStatus: "granted", account: "qa-user@example.invalid" },
        { app: "excel", status: "not_connected" },
      ],
      runs: [
        {
          runId: "qa-run-3",
          draftId: "qa-draft-granted",
          trigger: "manual",
          status: "succeeded",
          startedAt: nowIso,
          finishedAt: nowIso,
          counts: { found: 1, written: 1, skipped: 0 },
          error: null,
          summaryEmail: "not_sent",
          reconnectApp: "gmail",
        },
      ],
      expect: {
        lastRunPattern: /1 email added/i,
        needsReview: false,
      },
      makeListItem,
    },
  ];
}

function resolveApiFixture(pathname, fixture) {
  const { draft, connections, runs, makeListItem } = fixture;
  if (pathname === "/api/v1/drafts") return { status: 200, body: [makeListItem(draft)] };
  if (pathname === `/api/v1/drafts/${encodeURIComponent(draft.draftId)}` || pathname === `/api/v1/drafts/${draft.draftId}`) {
    return { status: 200, body: draft };
  }
  if (pathname === "/api/v1/connections") return { status: 200, body: connections };
  if (
    pathname === `/api/v1/drafts/${encodeURIComponent(draft.draftId)}/runs` ||
    pathname === `/api/v1/drafts/${draft.draftId}/runs`
  ) {
    return { status: 200, body: runs };
  }
  const runMatch = pathname.match(/^\/api\/v1\/runs\/([^/]+)$/);
  if (runMatch) {
    const found = runs.find((r) => r.runId === decodeURIComponent(runMatch[1]));
    return found ? { status: 200, body: found } : { status: 404, unmatched: true, body: { detail: "Not found" } };
  }
  if (
    pathname === `/api/v1/drafts/${encodeURIComponent(draft.draftId)}/schedule` ||
    pathname === `/api/v1/drafts/${draft.draftId}/schedule`
  ) {
    return {
      status: 200,
      body: { enabled: false, time: "09:00", timezone: "UTC", nextRunAt: null },
    };
  }
  if (pathname === `/api/v1/drafts/${draft.draftId}/activation`) {
    return { status: 404, body: { detail: "Not found" } };
  }
  return { status: 404, unmatched: true, body: { detail: "Not found" } };
}

async function runCase(browser, origin, fixture) {
  const context = await browser.newContext({ serviceWorkers: "block" });
  const jsErrors = [];
  const mutatingRequests = [];
  const blockedExternal = [];
  const apiHits = [];
  const unexpectedApi = [];
  const expected404Urls = new Set();

  await context.routeWebSocket("**/*", (socket) => {
    const url = new URL(socket.url());
    if (url.protocol === "ws:" && `http://${url.host}` === origin && !url.pathname.startsWith("/api/")) {
      socket.connectToServer(); // Local Vite HMR only.
    } else {
      blockedExternal.push(url.origin);
      socket.close();
    }
  });

  await context.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const method = req.method().toUpperCase();

    if (method !== "GET") {
      mutatingRequests.push({ method, path: url.pathname });
      return route.fulfill({ status: 405, body: "Method blocked by QA harness" });
    }

    if (url.pathname.startsWith("/api/v1/") || url.pathname === "/api/v1") {
      const res = resolveApiFixture(url.pathname, fixture);
      if (res.unmatched) unexpectedApi.push(url.pathname);
      apiHits.push({ path: url.pathname, status: res.status });
      if (res.status === 404 && !res.unmatched) expected404Urls.add(req.url());
      return route.fulfill({
        status: res.status,
        contentType: "application/json",
        headers: {
          "Access-Control-Allow-Origin": origin,
          "Access-Control-Allow-Credentials": "true",
        },
        body: JSON.stringify(res.body),
      });
    }

    if (url.origin === origin) {
      return route.continue();
    }

    blockedExternal.push(url.origin);
    return route.abort("blockedbyclient");
  });

  const page = await context.newPage();
  page.on("pageerror", (err) => jsErrors.push(String(err)));
  page.on("console", (msg) => {
    if (msg.type() !== "error") return;
    const text = msg.text();
    const locUrl = msg.location()?.url || "";
    if (text.includes("status of 404") && expected404Urls.has(locUrl)) {
      return;
    }
    jsErrors.push(text);
  });

  const targetUrl = `${origin}/drafts/${encodeURIComponent(fixture.draft.draftId)}`;
  await page.goto(targetUrl, { waitUntil: "networkidle", timeout: 15000 });
  await page.waitForSelector("h2:has-text('Last runs')", { timeout: 10000 });

  const bodyText = await page.locator("body").innerText();
  const hasLastRun = fixture.expect.lastRunPattern.test(bodyText);
  const hasNeedsReviewBanner = /Rows may already be in your file/i.test(bodyText);
  const needsReviewOk = fixture.expect.needsReview ? hasNeedsReviewBanner : !hasNeedsReviewBanner;
  const summaryNoteOk = /The summary email may not have been sent/i.test(bodyText);
  const heldNoteOk = !fixture.runs[0].held?.length ||
    (/1 email held back/i.test(bodyText) && bodyText.includes("Synthetic invoice #1"));

  const passed =
    hasLastRun &&
    needsReviewOk &&
    summaryNoteOk &&
    heldNoteOk &&
    unexpectedApi.length === 0 &&
    jsErrors.length === 0 &&
    mutatingRequests.length === 0;

  await context.close();

  return {
    id: fixture.id,
    passed,
    checks: {
      lastRunRendered: hasLastRun,
      needsReviewStateOk: needsReviewOk,
      unsentSummaryRendered: summaryNoteOk,
      heldEmailRendered: heldNoteOk,
      unexpectedApi: unexpectedApi.length,
      jsErrors: jsErrors.length,
      mutatingRequests: mutatingRequests.length,
    },
    apiHitsCount: apiHits.length,
    blockedExternalCount: blockedExternal.length,
    jsErrors,
    mutatingRequests,
  };
}

async function main() {
  const { dashboardUrl, logDir, requireReconnectUi } = parseArgs(process.argv.slice(2));
  const origin = validateLoopbackHttpUrl(dashboardUrl);
  mkdirSync(logDir, { recursive: true });

  const browser = await chromium.launch({ headless: true });
  const results = [];
  try {
    for (const fixture of buildCases()) {
      results.push(await runCase(browser, origin, fixture));
    }
  } finally {
    await browser.close();
  }

  const allBaselinePassed = results.every((r) => r.passed);
  const reconnectUiImplemented = false;
  const summary = {
    mode: "baseline-mock-contract",
    reconnectUiCoverage: "pending (not implemented)",
    requireReconnectUi,
    origin,
    totalCases: results.length,
    passedCases: results.filter((r) => r.passed).length,
    failedCases: results.filter((r) => !r.passed).length,
    baselinePassed: allBaselinePassed,
    results,
  };

  const logPath = join(logDir, `qa-reconnect-ui-${Date.now()}.json`);
  writeFileSync(logPath, JSON.stringify(summary, null, 2), "utf8");

  console.log(
    `[qa-reconnect-ui] baseline: ${allBaselinePassed ? "PASS" : "FAIL"} ` +
      `(${summary.passedCases}/${summary.totalCases} cases), ` +
      `reconnect-ui: PENDING, log: ${logPath}`,
  );

  if (!allBaselinePassed) process.exit(1);
  if (requireReconnectUi && !reconnectUiImplemented) {
    console.error("[qa-reconnect-ui] --require-reconnect-ui set, but reconnect UI coverage is pending.");
    process.exit(2);
  }
}

main().catch((err) => {
  console.error("[qa-reconnect-ui] fatal:", err?.message || err);
  process.exit(1);
});
