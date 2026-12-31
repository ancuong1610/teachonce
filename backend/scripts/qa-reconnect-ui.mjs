#!/usr/bin/env node
/**
 * Isolated synthetic QA harness for reconnect UI (#100/#102) and zero-invoice notices.
 * Uses root Playwright devDependency via createRequire; no absolute personal paths.
 * Strictly GET-only synthetic /api/v1 fixtures; blocks service workers, external
 * traffic, and other loopback ports. Never clicks Run/Try/Turn on/schedule/send
 * or connect/sign-in/disconnect controls inside the Apps panel.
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

function makeConnections({ gmail = "granted", sheets = "granted" } = {}) {
  return [
    { app: "gmail", status: "connected", grantStatus: gmail, account: "qa-user@example.invalid" },
    { app: "sheets", status: "connected", grantStatus: sheets, account: "qa-user@example.invalid" },
    { app: "excel", status: "not_connected" },
  ];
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
      description: "Gmail reconnect success + unsent summary; Apps detail pane",
      draft: makeDraft("qa-draft-gmail", "QA synthetic workflow (Gmail reconnect)"),
      connections: makeConnections({ gmail: "reconnect", sheets: "granted" }),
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
        summaryEmailNotSent: true,
        reconnectButtonLabel: "Sign in to Gmail again",
        absentButtonLabel: "Sign in to Google Sheets again",
        appsDetailHeading: "Gmail",
      },
      makeListItem,
    },
    {
      id: "case-2-sheets-reconnect-held",
      description: "Sheets reconnect held/unknown needsReview:true; Apps detail pane",
      draft: makeDraft("qa-draft-sheets", "QA synthetic workflow (Sheets reconnect)"),
      connections: makeConnections({ gmail: "granted", sheets: "reconnect" }),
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
        summaryEmailNotSent: true,
        reconnectButtonLabel: "Sign in to Google Sheets again",
        absentButtonLabel: "Sign in to Gmail again",
        appsDetailHeading: "Google Sheets",
      },
      makeListItem,
    },
    {
      id: "case-3-historical-hint-current-granted",
      description: "Historical Gmail hint; focus refresh granted->reconnect->granted",
      draft: makeDraft("qa-draft-granted", "QA synthetic workflow (historical hint, current granted)"),
      connections: makeConnections({ gmail: "granted", sheets: "granted" }),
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
        summaryEmailNotSent: true,
        reconnectButtonLabel: null,
        absentButtonLabel: "Sign in to Gmail again",
        focusTransitions: [{
          nextConnections: makeConnections({ gmail: "reconnect", sheets: "granted" }),
          expectButtonVisible: true,
          buttonLabel: "Sign in to Gmail again",
        }, {
          nextConnections: makeConnections(),
          expectButtonVisible: false,
          buttonLabel: "Sign in to Gmail again",
        }],
      },
      makeListItem,
    },
    {
      id: "case-4-zero-invoice-attempted",
      description: "Zero-invoice run with noNewInvoicesEmail: attempted (unconfirmed wording)",
      draft: makeDraft("qa-draft-zero-attempted", "QA synthetic workflow (zero invoices attempted)"),
      connections: makeConnections({ gmail: "granted", sheets: "granted" }),
      runs: [
        {
          runId: "qa-run-4",
          draftId: "qa-draft-zero-attempted",
          trigger: "manual",
          status: "succeeded",
          startedAt: nowIso,
          finishedAt: nowIso,
          counts: { found: 0, written: 0, skipped: 0 },
          error: null,
          noNewInvoicesEmail: "attempted",
        },
      ],
      expect: {
        lastRunPattern: /no new invoices/i,
        needsReview: false,
        summaryEmailNotSent: false,
        noNewInvoicesText: "The email saying there was nothing new is not confirmed as sent.",
        noNewInvoicesAbsentText: "TeachOnce emailed you that there was nothing new.",
        reconnectButtonLabel: null,
        absentButtonLabel: "Sign in to Gmail again",
      },
      makeListItem,
    },
    {
      id: "case-5-zero-invoice-sent",
      description: "Zero-invoice run with noNewInvoicesEmail: sent",
      draft: makeDraft("qa-draft-zero-sent", "QA synthetic workflow (zero invoices sent)"),
      connections: makeConnections({ gmail: "granted", sheets: "granted" }),
      runs: [
        {
          runId: "qa-run-5",
          draftId: "qa-draft-zero-sent",
          trigger: "manual",
          status: "succeeded",
          startedAt: nowIso,
          finishedAt: nowIso,
          counts: { found: 0, written: 0, skipped: 0 },
          error: null,
          noNewInvoicesEmail: "sent",
        },
      ],
      expect: {
        lastRunPattern: /no new invoices/i,
        needsReview: false,
        summaryEmailNotSent: false,
        noNewInvoicesText: "TeachOnce emailed you that there was nothing new.",
        noNewInvoicesAbsentText: "The email saying there was nothing new is not confirmed as sent.",
        reconnectButtonLabel: null,
        absentButtonLabel: "Sign in to Gmail again",
      },
      makeListItem,
    },
  ];
}

function resolveApiFixture(pathname, fixture, currentConnections) {
  const { draft, runs, makeListItem } = fixture;
  if (pathname === "/api/v1/drafts") return { status: 200, body: [makeListItem(draft)] };
  if (pathname === `/api/v1/drafts/${encodeURIComponent(draft.draftId)}` || pathname === `/api/v1/drafts/${draft.draftId}`) {
    return { status: 200, body: draft };
  }
  if (pathname === "/api/v1/connections") return { status: 200, body: currentConnections };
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
  let currentConnections = fixture.connections;
  let connectionsGets = 0;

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
      if (url.pathname === "/api/v1/connections") connectionsGets += 1;
      const res = resolveApiFixture(url.pathname, fixture, currentConnections);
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
  const summaryNoteOk = fixture.expect.summaryEmailNotSent
    ? /The summary email may not have been sent/i.test(bodyText)
    : !/The summary email may not have been sent/i.test(bodyText);
  const heldNoteOk = !fixture.runs[0].held?.length ||
    (/1 email held back/i.test(bodyText) && bodyText.includes("Synthetic invoice #1"));

  let noNewInvoicesOk = true;
  if (fixture.expect.noNewInvoicesText) {
    const hasExpected = bodyText.includes(fixture.expect.noNewInvoicesText);
    const lacksWrong = !fixture.expect.noNewInvoicesAbsentText ||
      !bodyText.includes(fixture.expect.noNewInvoicesAbsentText);
    noNewInvoicesOk = hasExpected && lacksWrong;
  }

  let reconnectButtonOk = true;
  let appsDetailPaneOk = true;
  if (fixture.expect.reconnectButtonLabel) {
    const btn = page.getByRole("button", { name: fixture.expect.reconnectButtonLabel, exact: true });
    await btn.waitFor({ state: "visible", timeout: 5000 }).catch(() => {});
    const isVisible = await btn.isVisible();
    const absentVisible = fixture.expect.absentButtonLabel
      ? await page.getByRole("button", { name: fixture.expect.absentButtonLabel, exact: true }).isVisible()
      : false;
    reconnectButtonOk = isVisible && !absentVisible;

    if (isVisible && fixture.expect.appsDetailHeading) {
      // Click only the card's Sign in button to open the Apps panel (never click Sign in again inside the panel).
      await btn.click();
      const dialog = page.locator("dialog[aria-labelledby='apps-h']");
      await dialog.waitFor({ state: "visible", timeout: 5000 }).catch(() => {});
      const dialogOpen = await dialog.isVisible();
      if (dialogOpen) {
        await dialog.getByText("TeachOnce uses it to").waitFor({ state: "visible", timeout: 5000 }).catch(() => {});
      }
      const dialogText = dialogOpen ? await dialog.innerText() : "";
      const hasAppDetail =
        dialogText.includes(fixture.expect.appsDetailHeading) &&
        /TeachOnce uses it to/i.test(dialogText) &&
        /TeachOnce's access has ended\. Press Sign in again\./i.test(dialogText);
      const closeBtn = dialog.getByRole("button", { name: "Close", exact: true });
      if (dialogOpen && await closeBtn.isVisible()) {
        await closeBtn.click({ timeout: 3000 }).catch(() => {});
        await dialog.waitFor({ state: "hidden", timeout: 5000 }).catch(() => {});
      }
      const closed = !(await dialog.isVisible());
      appsDetailPaneOk = dialogOpen && hasAppDetail && closed;
    }
  } else if (fixture.expect.absentButtonLabel) {
    const asks = page.getByRole("button", { name: /^Sign in to (Gmail|Google Sheets) again$/ });
    reconnectButtonOk = connectionsGets > 0 && (await asks.count()) === 0;
  }

  let focusRefreshOk = true;
  let focusRefreshConnectionsDelta = 0;
  // Use a case that never opens Apps, so its close event cannot satisfy a focus check.
  for (const { nextConnections, expectButtonVisible, buttonLabel } of fixture.expect.focusTransitions ?? []) {
    const beforeGets = connectionsGets;
    currentConnections = nextConnections;
    await page.evaluate(() => window.dispatchEvent(new Event("focus")));
    const targetBtn = page.getByRole("button", { name: buttonLabel, exact: true });
    if (expectButtonVisible) {
      await targetBtn.waitFor({ state: "visible", timeout: 5000 }).catch(() => {});
      focusRefreshOk = await targetBtn.isVisible();
    } else {
      await targetBtn.waitFor({ state: "hidden", timeout: 5000 }).catch(() => {});
      focusRefreshOk = (await targetBtn.count()) === 0;
    }
    focusRefreshConnectionsDelta += connectionsGets - beforeGets;
    if (!focusRefreshOk || connectionsGets === beforeGets) {
      focusRefreshOk = false;
      break;
    }
  }

  const passed =
    hasLastRun &&
    needsReviewOk &&
    summaryNoteOk &&
    heldNoteOk &&
    noNewInvoicesOk &&
    reconnectButtonOk &&
    appsDetailPaneOk &&
    focusRefreshOk &&
    blockedExternal.length === 0 &&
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
      noNewInvoicesOk,
      reconnectButtonOk,
      appsDetailPaneOk,
      focusRefreshOk,
      focusRefreshConnectionsDelta,
      unexpectedApi: unexpectedApi.length,
      jsErrors: jsErrors.length,
      mutatingRequests: mutatingRequests.length,
    },
    apiHitsCount: apiHits.length,
    connectionsGets,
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

  const allPassed = results.every((r) => r.passed);
  const reconnectChecksPassed = results.every(
    (r) => r.checks.reconnectButtonOk && r.checks.appsDetailPaneOk && r.checks.focusRefreshOk,
  );
  const summary = {
    mode: "reconnect-ui-and-notices-mock-contract",
    reconnectUiCoverage: reconnectChecksPassed ? "PASS" : "FAIL",
    requireReconnectUi,
    origin,
    totalCases: results.length,
    passedCases: results.filter((r) => r.passed).length,
    failedCases: results.filter((r) => !r.passed).length,
    baselinePassed: allPassed,
    results,
  };

  const logPath = join(logDir, `qa-reconnect-ui-${Date.now()}.json`);
  writeFileSync(logPath, JSON.stringify(summary, null, 2), "utf8");

  console.log(
    `[qa-reconnect-ui] result: ${allPassed ? "PASS" : "FAIL"} ` +
      `(${summary.passedCases}/${summary.totalCases} cases), ` +
      `reconnect-ui: ${summary.reconnectUiCoverage}, log: ${logPath}`,
  );

  if (requireReconnectUi && !reconnectChecksPassed) {
    console.error("[qa-reconnect-ui] --require-reconnect-ui set, and reconnect UI checks failed.");
    process.exit(2);
  }
  if (!allPassed) process.exit(1);
}

main().catch((err) => {
  console.error("[qa-reconnect-ui] fatal:", err?.message || err);
  process.exit(1);
});
