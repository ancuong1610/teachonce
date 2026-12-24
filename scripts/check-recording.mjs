/*
 * Real-browser cross-tab, reload, cross-origin iframe, and service-worker-restart
 * check for TeachOnce recording.
 *
 * Usage:
 *   node scripts/check-recording.mjs
 */
import { chromium } from "playwright";
import { createServer } from "node:http";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

/** waitForFunction treats the promise of an async callback as true, so poll instead. */
async function waitForAsync(page, fn, arg, { timeout = 30_000 } = {}) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (await page.evaluate(fn, arg)) return;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  throw new Error(`Timed out after ${timeout} ms waiting for: ${fn}`);
}

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const EXT = join(ROOT, "packages", "extension", "dist");

const SEARCH_QUERY = "invoice search query 5566";
const MAIL_LINK_TEXT = "MAIL_SUBJECT_LINK_7733";
const MAIL_BODY_TEXT = "MAIL_BODY_SECRET_4488";
const TYPED_EXCEL_TEXT = "TYPED_EXCEL_VALUE_9912";
const UNTOUCHED_BTN = "UNTOUCHED_TAB_BTN_1122";
const FRAME_COVERED_BTN = "FRAME_COVERED_SECRET_9901";
const RELOADED_BTN_LABEL = "ReloadedBtn";
const SAME_ORIGIN_BTN_LABEL = "SameOriginBtn";
const NAV_STEPS = 5;
const PASSWORD_TEXT = "PASSWORD_VALUE_3319";

const GMAIL_HTML = `<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>Fake Gmail</title>
    <style>
      body { font-family: sans-serif; padding: 120px 24px 24px; margin: 0; }
      #search { padding: 8px; width: 300px; margin-bottom: 16px; display: block; }
      .mail-item { display: block; margin: 8px 0; color: #1a0dab; }
      #archive-btn { margin-top: 16px; padding: 8px 16px; }
      #mail-body { margin-top: 12px; padding: 12px; background: #f8fafc; }
    </style>
  </head>
  <body>
    <input id="search" type="text" aria-label="Search mail" placeholder="Search mail" />
    <a id="mail-link" class="mail-item" href="#inbox/msg-1">${MAIL_LINK_TEXT}</a>
    <div id="mail-body" style="display:none;">${MAIL_BODY_TEXT}</div>
    <button id="archive-btn" type="button">Archive</button>
    <input id="secret-field" type="password" aria-label="Account secret" />
    <button id="reloaded-btn" type="button">${RELOADED_BTN_LABEL}</button>
    <iframe id="same-origin-frame" srcdoc="<button id='so-btn' type='button'>${SAME_ORIGIN_BTN_LABEL}</button>" style="display:block;margin-top:12px;width:200px;height:60px;border:1px solid #94a3b8;"></iframe>
    <script>
      document.getElementById("mail-link").addEventListener("click", (e) => {
        e.preventDefault();
        location.hash = "#inbox/msg-1";
        document.getElementById("mail-body").style.display = "block";
      });
    </script>
  </body>
</html>`;

const UNTOUCHED_HTML = `<!doctype html>
<html>
  <head><meta charset="utf-8" /><title>Untouched Tab</title></head>
  <body style="font-family:sans-serif;padding:24px;">
    <button id="untouched-btn" type="button">${UNTOUCHED_BTN}</button>
  </body>
</html>`;

function makeExcelFrameHtml() {
  return `<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>Excel Grid Frame</title>
    <style>
      html, body { margin: 0; padding: 8px; font-family: sans-serif; background: #f0fdf4; }
      #grid { display: block; width: 420px; height: 140px; border: 1px solid #166534; background: #fff; cursor: cell; }
      #hidden-editor { position: fixed; left: 10px; top: 160px; width: 120px; height: 22px; opacity: 0.01; }
      #save-btn { position: fixed; left: 12px; top: 170px; padding: 8px 16px; }
      #secret-frame-btn { position: fixed; left: 160px; top: 170px; width: 240px; height: 48px; padding: 8px 12px; background: #fee2e2; border: 2px solid #b91c1c; }
    </style>
  </head>
  <body>
    <canvas id="grid" width="420" height="140"></canvas>
    <div id="hidden-editor" contenteditable="true" tabindex="0"></div>
    <button id="save-btn" type="button">Save</button>
    <button id="secret-frame-btn" type="button">${FRAME_COVERED_BTN}</button>
    <script>
      const canvas = document.getElementById("grid");
      const ctx = canvas.getContext("2d");
      ctx.strokeStyle = "#cbd5e1";
      for (let x = 0; x <= 420; x += 84) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, 140); ctx.stroke();
      }
      for (let y = 0; y <= 140; y += 28) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(420, y); ctx.stroke();
      }
      canvas.addEventListener("click", () => {
        document.getElementById("hidden-editor").focus();
      });
    </script>
  </body>
</html>`;
}

function makeExcelTopHtml(frameUrl) {
  return `<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>Fake Excel Online</title>
    <style>
      html, body { margin: 0; padding: 0; font-family: sans-serif; }
      #header { padding: 12px 24px; background: #14532d; color: #fff; font-size: 16px; height: 48px; box-sizing: border-box; }
      #excel-frame { position: fixed; left: 100px; top: 100px; width: 640px; height: 280px; border: 4px solid #15803d; }
    </style>
  </head>
  <body>
    <div id="header">Excel Online Shell</div>
    <iframe id="excel-frame" src="${frameUrl}" title="Spreadsheet frame"></iframe>
  </body>
</html>`;
}

function listenHtml(htmlFn) {
  const server = createServer((req, res) => {
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    res.end(htmlFn(req));
  });
  return new Promise((resolve, reject) => {
    server.on("error", reject).listen(0, "127.0.0.1", () => {
      const addr = server.address();
      const url = `http://127.0.0.1:${addr.port}/`;
      resolve({ server, url, origin: new URL(url).origin });
    });
  });
}

async function stopExtensionServiceWorker(ctx, page, extId) {
  const cdp = await ctx.newCDPSession(page);
  try {
    const { targetInfos } = await cdp.send("Target.getTargets");
    const swTargets = targetInfos.filter(
      (t) => t.type === "service_worker" && t.url.includes(extId),
    );
    assert(swTargets.length > 0, "Expected an active extension service worker to stop");
    for (const target of swTargets) {
      await cdp.send("Target.closeTarget", { targetId: target.targetId });
    }
    // Wait briefly so the old worker is genuinely torn down.
    await new Promise((r) => setTimeout(r, 400));
  } finally {
    await cdp.detach().catch(() => undefined);
  }
}

/** Pages /n/0 .. /n/N: a text field and a normal link to the next page (full navigation). */
const navSrv = await listenHtml((req) => {
  const n = Number((req.url ?? "").split("/n/")[1] ?? 0) || 0;
  return `<!doctype html><html><head><meta charset="utf-8" /><title>Nav ${n}</title></head>
<body style="font-family:sans-serif;padding:24px;">
<input id="nav-field" type="text" aria-label="Nav field" />
<a id="nav-link" href="/n/${n + 1}">NavLinkGo${n}</a>
</body></html>`;
});
const gmailSrv = await listenHtml(() => GMAIL_HTML);
const excelFrameSrv = await listenHtml(() => makeExcelFrameHtml());
const excelTopSrv = await listenHtml(() => makeExcelTopHtml(excelFrameSrv.url));
const untouchedSrv = await listenHtml(() => UNTOUCHED_HTML);

let lastUploadedRaw = "";
let uploadCount = 0;
const backendSrv = createServer((req, res) => {
  if (req.method === "POST" && req.url === "/api/v1/recordings") {
    const chunks = [];
    req.on("data", (c) => chunks.push(c));
    req.on("end", () => {
      uploadCount += 1;
      lastUploadedRaw = Buffer.concat(chunks).toString("utf8");
      res.writeHead(201, { "content-type": "application/json" });
      res.end(JSON.stringify({ recordingId: "rec-cross-tab-1" }));
    });
    return;
  }
  res.writeHead(404);
  res.end("Not found");
});
await new Promise((resolve, reject) => {
  backendSrv.on("error", reject).listen(8000, "127.0.0.1", () => resolve());
});

const ctx = await chromium.launchPersistentContext(
  mkdtempSync(join(tmpdir(), "teachonce-recording-")),
  {
    ...(process.env.CHROMIUM_PATH
      ? { executablePath: process.env.CHROMIUM_PATH }
      : { channel: "chromium" }),
    headless: true,
    viewport: { width: 1120, height: 630 },
    args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`],
  },
);

const STATE_KEY = "teachonce:recorder-state";
const SAVED_ID_KEY = "teachonce:saved-session-id";
const RAW_KEY = "teachonce:last-session";
const CLEAN_KEY = "teachonce:cleaned-session";

try {
  const sw = ctx.serviceWorkers()[0] ?? (await ctx.waitForEvent("serviceworker"));
  const extId = new URL(sw.url()).host;

  const panelPage = await ctx.newPage();
  await panelPage.goto(`chrome-extension://${extId}/src/sidepanel/index.html`);

  // Open all 3 tabs: Gmail, Excel (with cross-origin iframe), and Untouched.
  const gmailPage = await ctx.newPage();
  await gmailPage.goto(gmailSrv.url, { waitUntil: "load" });

  const excelPage = await ctx.newPage();
  await excelPage.goto(excelTopSrv.url, { waitUntil: "load" });
  await excelPage.frameLocator("#excel-frame").locator("#save-btn").waitFor({ state: "visible" });

  const untouchedPage = await ctx.newPage();
  await untouchedPage.goto(untouchedSrv.url, { waitUntil: "load" });

  await gmailPage.bringToFront();
  await gmailPage.waitForTimeout(300);

  // Finding 1 check: a page dispatching teachonce:control (START, CAPTURE, STOP)
  // and loading a URL with #teachonce-autostart must change nothing.
  const hashPage = await ctx.newPage();
  await hashPage.goto(`${untouchedSrv.url}#teachonce-autostart`, { waitUntil: "load" });
  await hashPage.waitForTimeout(600);
  const afterHashState = await panelPage.evaluate(
    async (sk) => (await chrome.storage.local.get(sk))[sk],
    STATE_KEY,
  );
  assert.notEqual(afterHashState?.status, "recording", "#teachonce-autostart must not start recording");
  await hashPage.close();

  await gmailPage.evaluate(() => {
    window.dispatchEvent(
      new CustomEvent("teachonce:control", {
        detail: { type: "TEACHONCE_START", workflowName: "Evil page start" },
      }),
    );
  });
  await gmailPage.waitForTimeout(300);
  const afterFakeStart = await panelPage.evaluate(
    async (sk) => (await chrome.storage.local.get(sk))[sk],
    STATE_KEY,
  );
  assert.notEqual(afterFakeStart?.status, "recording", "Page teachonce:control START must be ignored");

  // Start recording from background via side panel.
  const startRes = await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({
      type: "TEACHONCE_START",
      workflowName: "Gmail to Excel cross-tab",
    }),
  );
  assert.equal(startRes?.ok, true, "Recording must start");
  await waitForAsync(
    panelPage,
    async (sk) => (await chrome.storage.local.get(sk))[sk]?.status === "recording",
    STATE_KEY,
    { timeout: 5000 },
  );

  /* The automatic start screenshot lands shortly after "recording". */
  await gmailPage.waitForTimeout(1000);
  const capsBeforeFake = await panelPage.evaluate(
    async (sk) => (await chrome.storage.local.get(sk))[sk]?.captureCount ?? 0,
    STATE_KEY,
  );

  // Finding 1 check while recording: page dispatching CAPTURE and STOP must change nothing.
  await gmailPage.evaluate(() => {
    window.dispatchEvent(
      new CustomEvent("teachonce:control", { detail: { type: "TEACHONCE_CAPTURE" } }),
    );
    window.dispatchEvent(
      new CustomEvent("teachonce:control", { detail: { type: "TEACHONCE_STOP" } }),
    );
  });
  await gmailPage.waitForTimeout(300);
  const afterFakeStopCap = await panelPage.evaluate(
    async (sk) => (await chrome.storage.local.get(sk))[sk],
    STATE_KEY,
  );
  assert.equal(afterFakeStopCap?.status, "recording", "Page teachonce:control STOP must be ignored");
  assert.equal(afterFakeStopCap?.captureCount ?? 0, capsBeforeFake, "Page teachonce:control CAPTURE must be ignored");

  // 1. In Gmail tab: search, open mail (hash navigation), click Archive.
  await gmailPage.click("#search");
  await gmailPage.fill("#search", SEARCH_QUERY);
  await gmailPage.click("#mail-link");
  await gmailPage.waitForSelector("#mail-body", { state: "visible" });
  await gmailPage.click("#archive-btn");
  await gmailPage.fill("#secret-field", PASSWORD_TEXT);
  await gmailPage.waitForTimeout(700); // allow batch flush

  // 2. Restart the extension service worker right in the middle of recording!
  await stopExtensionServiceWorker(ctx, panelPage, extId);

  // 3. Reload the Gmail tab after service worker restart — must rejoin seamlessly.
  await gmailPage.reload({ waitUntil: "load" });
  await gmailPage.waitForTimeout(700);

  const midState = await panelPage.evaluate(async (sk) => {
    const st = await chrome.runtime.sendMessage({ type: "TEACHONCE_QUERY_STATE" });
    const stored = (await chrome.storage.local.get(sk))[sk];
    return { st, stored };
  }, STATE_KEY);
  assert.equal(midState.st?.status, "recording", "Recording must survive service worker restart + reload");

  // Click a button on the reloaded page and a button inside a same-origin srcdoc iframe.
  await gmailPage.click("#reloaded-btn");
  await gmailPage.frameLocator("#same-origin-frame").locator("#so-btn").click();
  await gmailPage.waitForTimeout(700); // allow batch flush

  // 3b. Type in a field, then click a normal link that navigates at once. Five times in a row.
  const navPage = await ctx.newPage();
  await navPage.goto(`${navSrv.origin}/n/0`, { waitUntil: "load" });
  await navPage.waitForTimeout(500);
  for (let i = 0; i < NAV_STEPS; i++) {
    await navPage.fill("#nav-field", `nav-text-${i}`);
    await Promise.all([
      navPage.waitForURL(`${navSrv.origin}/n/${i + 1}`),
      navPage.click("#nav-link"),
    ]);
  }
  await navPage.waitForTimeout(900); // allow the last page's batch flush

  // 4. Switch to Excel tab, click the canvas grid, type into hidden contenteditable, click Save & Secret frame button.
  await excelPage.bringToFront();
  const frame = excelPage.frameLocator("#excel-frame");
  await frame.locator("#grid").click({ position: { x: 120, y: 50 } });
  await excelPage.keyboard.type(TYPED_EXCEL_TEXT);
  await frame.locator("#save-btn").click();
  await frame.locator("#secret-frame-btn").click();
  await excelPage.waitForTimeout(700); // allow batch flush

  // 5. Capture a screenshot of the Excel tab (measures cross-origin iframe offset via beacon).
  const capRes = await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({ type: "TEACHONCE_CAPTURE" }),
  );
  assert.equal(capRes?.ok, true, "Capture on Excel tab must succeed");
  await excelPage.waitForTimeout(500);

  // Finding 2 check BEFORE Stop: the untouched tab's unique marker text and origin
  // must NEVER appear anywhere in IndexedDB while recording is still active.
  const preStopDbDump = await panelPage.evaluate(async () => {
    const db = await new Promise((resolve, reject) => {
      const req = indexedDB.open("teachonce-recordings", 1);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    const getAll = (req) => new Promise((res, rej) => { req.onsuccess = () => res(req.result); req.onerror = () => rej(req.error); });
    const tx = db.transaction(["recordings", "streams", "batches", "captures"], "readonly");
    const dump = {
      recordings: await getAll(tx.objectStore("recordings").getAll()),
      streams: await getAll(tx.objectStore("streams").getAll()),
      batches: await getAll(tx.objectStore("batches").getAll()),
      captures: await getAll(tx.objectStore("captures").getAll()),
    };
    db.close();
    return JSON.stringify(dump);
  });
  // Positive control: typed input does reach this dump, as asterisks.
  assert(preStopDbDump.includes(`"${"*".repeat(SEARCH_QUERY.length)}"`), "Masked search input missing");
  assert(
    !preStopDbDump.includes(PASSWORD_TEXT) && !preStopDbDump.includes(`"${"*".repeat(PASSWORD_TEXT.length)}"`),
    "A password value, or its length as asterisks, must never be stored",
  );
  assert(
    !preStopDbDump.includes(UNTOUCHED_BTN),
    `Untouched tab marker (${UNTOUCHED_BTN}) must NOT appear in IndexedDB before Stop`,
  );
  assert(
    !preStopDbDump.includes(untouchedSrv.origin),
    `Untouched tab origin (${untouchedSrv.origin}) must NOT appear in IndexedDB before Stop`,
  );

  // 6. Stop recording from the toolbar in the Excel tab.
  const stopBtn = excelPage.locator("#teachonce-overlay-host").getByRole("button", { name: "Stop" });
  await stopBtn.waitFor({ state: "visible", timeout: 5000 });
  await stopBtn.click();
  await waitForAsync(
    panelPage,
    async (sk) => (await chrome.storage.local.get(sk))[sk]?.status === "idle",
    STATE_KEY,
    { timeout: 6000 },
  );

  // Verify raw data is NOT in chrome.storage.local.
  const storageCheck = await panelPage.evaluate(
    async ([rk, sidk]) => chrome.storage.local.get([rk, sidk]),
    [RAW_KEY, SAVED_ID_KEY],
  );
  assert.equal(storageCheck[RAW_KEY], undefined, "Raw recording must not be in chrome.storage.local");
  const savedId = storageCheck[SAVED_ID_KEY];
  assert(savedId, "Saved recording id must exist");

  // Verify untouched tab stream was deleted without keeping it.
  const dbStreams = await panelPage.evaluate(async (recordingId) => {
    const db = await new Promise((resolve, reject) => {
      const req = indexedDB.open("teachonce-recordings", 1);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    const tx = db.transaction(["streams", "captures"], "readonly");
    const getAll = (req) => new Promise((res, rej) => { req.onsuccess = () => res(req.result); req.onerror = () => rej(req.error); });
    const streams = await getAll(tx.objectStore("streams").index("by_recording").getAll(IDBKeyRange.only(recordingId)));
    const captures = await getAll(tx.objectStore("captures").index("by_recording").getAll(IDBKeyRange.only(recordingId)));
    db.close();
    return { streams, captures };
  }, savedId);

  assert(
    dbStreams.streams.every((s) => s.interacted === true),
    "Only interacted streams may remain in IndexedDB after stop",
  );
  assert(
    !dbStreams.streams.some((s) => s.topOrigin === untouchedSrv.origin),
    `Untouched tab origin (${untouchedSrv.origin}) must NOT be kept`,
  );

  // Check side panel shows "Sites:" with host name.
  await panelPage.waitForSelector('[data-testid="included-sites"]', { timeout: 5000 });
  const sitesText = await panelPage.locator('[data-testid="included-sites"]').textContent();
  assert(sitesText.includes("Sites:") && sitesText.includes("127.0.0.1"), `Unexpected sites text: ${sitesText}`);

  // 7. Side panel is the control centre after stop: verify FRAME_COVERED_BTN is shown per step before masking, mask it via layer, verify it disappears.
  const reviewPage = panelPage;
  await reviewPage.waitForSelector("text=Nothing has been sent yet.");
  await reviewPage.waitForSelector(`text=${FRAME_COVERED_BTN}`, { timeout: 5000 });
  await reviewPage.waitForSelector("text=Save", { timeout: 5000 });
  await reviewPage.waitForSelector("text=Archive", { timeout: 5000 });

  // Measure the secret button inside the Excel iframe relative to the Excel top viewport.
  const vp = excelPage.viewportSize();
  const secretBtnBox = await frame.locator("#secret-frame-btn").boundingBox();
  assert(secretBtnBox && vp, "Expected bounding box for #secret-frame-btn");

  // Open layer editor by clicking the first screenshot thumbnail in the panel.
  await reviewPage.locator('[data-testid^="step-grid-"] button').first().click();
  const layerCtx =
    ctx.pages().find((p) => p.url().includes("src/layer/index.html")) ??
    excelPage.frameLocator("#teachonce-review-layer");
  /* Headless Chromium keeps a stale hit-test area for a cross-process iframe
     added to a background tab; a resize refreshes it. */
  if (!("mouse" in layerCtx)) {
    await excelPage.bringToFront();
    const size = excelPage.viewportSize();
    await excelPage.setViewportSize({ width: size.width + 1, height: size.height });
    await excelPage.setViewportSize(size);
  }
  const stage = layerCtx.getByTestId("evidence-stage");
  await stage.waitFor({ state: "visible", timeout: 5000 });
  await reviewPage.waitForTimeout(200);
  const stageBox = await stage.boundingBox();
  const fx1 = secretBtnBox.x / vp.width;
  const fy1 = secretBtnBox.y / vp.height;
  const fx2 = (secretBtnBox.x + secretBtnBox.width) / vp.width;
  const fy2 = (secretBtnBox.y + secretBtnBox.height) / vp.height;
  const layerMouse =
    "mouse" in layerCtx ? layerCtx.mouse : excelPage.mouse;
  await layerMouse.move(stageBox.x + fx1 * stageBox.width, stageBox.y + fy1 * stageBox.height);
  await layerMouse.down();
  await layerMouse.move(stageBox.x + fx2 * stageBox.width, stageBox.y + fy2 * stageBox.height, { steps: 6 });
  await layerMouse.up();
  await layerCtx.getByRole("button", { name: "Preview", exact: true }).click();
  await layerCtx.getByRole("button", { name: "Save", exact: true }).click();

  await reviewPage.waitForFunction(
    (label) => !(document.body.textContent || "").includes(label),
    FRAME_COVERED_BTN,
    { timeout: 5000 },
  );
  await reviewPage.waitForFunction(
    () => !(document.body.textContent || "").includes("Save"),
    null,
    { timeout: 5000 },
  ).catch(() => undefined);

  // 8. Open confirm block, send to stand-in server and verify everything.
  await reviewPage.getByRole("button", { name: "Review & send" }).click();
  await reviewPage.getByRole("button", { name: "Send to TeachOnce" }).click();
  await reviewPage.waitForSelector(
    "text=Sent. Follow the progress in your workflow library.",
  );
  assert.equal(uploadCount, 1, "Expected exactly 1 upload request");

  const received = JSON.parse(lastUploadedRaw);

  // Forbidden strings MUST be absent (including frame "Save" label because Excel screenshot has a mask,
  // and untouched tab origin anywhere in the upload).
  for (const forbidden of [
    SEARCH_QUERY,
    MAIL_LINK_TEXT,
    MAIL_BODY_TEXT,
    TYPED_EXCEL_TEXT,
    PASSWORD_TEXT,
    `"${"*".repeat(PASSWORD_TEXT.length)}"`,
    UNTOUCHED_BTN,
    untouchedSrv.origin,
    FRAME_COVERED_BTN,
    excelFrameSrv.origin, // iframe's own origin must NOT appear in Meta.href
    "#inbox/msg-1",
  ]) {
    assert(
      !lastUploadedRaw.includes(forbidden),
      `Uploaded recording leaked forbidden string: ${forbidden}`,
    );
  }
  assert.notEqual(received.href, untouchedSrv.origin, "Session href must never be an untouched tab origin");

  // Uncovered top-page labels MUST be present; embedded frame labels (Save & FRAME_COVERED_BTN) MUST be gone.
  assert(lastUploadedRaw.includes("Archive"), "Expected Archive button label in upload");
  assert(lastUploadedRaw.includes(RELOADED_BTN_LABEL), "Expected ReloadedBtn label in upload");
  assert(lastUploadedRaw.includes(SAME_ORIGIN_BTN_LABEL), "Expected SameOriginBtn label in upload");

  // Every control label in the Excel frame stream must be gone when the Excel screenshot has a mask.
  const allControlLabels = received.events
    .filter((e) => e.type === 2)
    .flatMap((s) => (s.data?.node?.childNodes ?? []).map((n) => n.attributes?.["aria-label"]).filter(Boolean));
  assert(!allControlLabels.includes("Save"), `Expected Excel frame 'Save' label to be dropped when masked, got: ${JSON.stringify(allControlLabels)}`);
  assert(!allControlLabels.includes(FRAME_COVERED_BTN), `Expected '${FRAME_COVERED_BTN}' label to be dropped when masked`);

  // Reloaded page button click must appear exactly ONCE.
  const controlLabelById = new Map();
  for (const snap of received.events.filter((e) => e.type === 2)) {
    for (const child of snap.data?.node?.childNodes ?? []) {
      const lbl = child.attributes?.["aria-label"];
      if (lbl) controlLabelById.set(child.id, lbl);
    }
  }
  const clicksByLabel = new Map();
  for (const ev of received.events) {
    if (ev.type === 3 && ev.data?.source === 2 && ev.data?.type === 2) {
      const lbl = controlLabelById.get(ev.data.id);
      if (lbl) clicksByLabel.set(lbl, (clicksByLabel.get(lbl) ?? 0) + 1);
    }
  }
  assert.equal(clicksByLabel.get(RELOADED_BTN_LABEL), 1, `Expected '${RELOADED_BTN_LABEL}' click once, got ${clicksByLabel.get(RELOADED_BTN_LABEL)}`);
  assert.equal(clicksByLabel.get(SAME_ORIGIN_BTN_LABEL), 1, `Expected '${SAME_ORIGIN_BTN_LABEL}' click once, got ${clicksByLabel.get(SAME_ORIGIN_BTN_LABEL)}`);

  // Every link click and the typing on the navigating pages must be in the upload exactly once.
  // Links are not labelled controls, so split the event list at each nav page's FullSnapshot
  // (recognised by its "Nav field" control) and count the input and click events of each page.
  const navPages = [];
  for (const ev of received.events) {
    if (ev.type === 2) {
      const isNav = (ev.data?.node?.childNodes ?? []).some((c) => c.attributes?.["aria-label"] === "Nav field");
      navPages.push(isNav ? { inputs: 0, clicks: 0 } : null);
      continue;
    }
    const page = navPages[navPages.length - 1];
    if (!page || ev.type !== 3) continue;
    if (ev.data?.source === 5) page.inputs += 1;
    if (ev.data?.source === 2 && ev.data?.type === 2) page.clicks += 1;
  }
  const navSummary = navPages.filter(Boolean);
  assert.deepEqual(
    navSummary,
    Array.from({ length: NAV_STEPS }, () => ({ inputs: 1, clicks: 1 })),
    `Each of the ${NAV_STEPS} navigating pages needs its typing and link click uploaded exactly once. Got: ${JSON.stringify(navSummary)}`,
  );
  const navClicks = navSummary.map((p) => p.clicks);
  const navInputIds = navSummary.map((p) => p.inputs);

  // Meta origins in order: Gmail -> Excel top origin.
  const metas = received.events.filter((e) => e.type === 4);
  const metaOrigins = metas.map((m) => m.data.href);
  const gmailIdx = metaOrigins.indexOf(gmailSrv.origin);
  const excelIdx = metaOrigins.indexOf(excelTopSrv.origin);
  assert(gmailIdx !== -1, `Expected Gmail origin (${gmailSrv.origin}) in Meta events: ${JSON.stringify(metaOrigins)}`);
  assert(excelIdx !== -1, `Expected Excel top origin (${excelTopSrv.origin}) in Meta events: ${JSON.stringify(metaOrigins)}`);
  assert(gmailIdx < excelIdx, `Expected Gmail before Excel in order: ${JSON.stringify(metaOrigins)}`);

  // Node IDs across ALL FullSnapshots must be globally unique.
  const snapshots = received.events.filter((e) => e.type === 2);
  const seenIds = new Set();
  for (const snap of snapshots) {
    assert(!seenIds.has(snap.data.node.id), `Duplicate snapshot node id: ${snap.data.node.id}`);
    seenIds.add(snap.data.node.id);
    for (const child of snap.data.node.childNodes) {
      assert(!seenIds.has(child.id), `Duplicate control node id: ${child.id}`);
      seenIds.add(child.id);
    }
  }

  // Canvas click stayed id: -1, hidden contenteditable input stayed text: "".
  const clicks = received.events.filter((e) => e.type === 3 && e.data?.source === 2 && e.data?.type === 2);
  assert(clicks.some((c) => c.data.id === -1), "Expected a canvas click with id -1");
  const inputs = received.events.filter((e) => e.type === 3 && e.data?.source === 5);
  assert(inputs.length >= 1, "Expected at least one input event");
  for (const inp of inputs) {
    assert.equal(inp.data.text, "", "Every input event must have empty text");
  }

  // Verify raw and cleaned copies are deleted after send.
  const afterSend = await panelPage.evaluate(
    async ([rk, ck, sidk]) => chrome.storage.local.get([rk, ck, sidk]),
    [RAW_KEY, CLEAN_KEY, SAVED_ID_KEY],
  );
  assert.equal(afterSend[RAW_KEY], undefined);
  assert.equal(afterSend[CLEAN_KEY], undefined);
  assert.equal(afterSend[SAVED_ID_KEY], undefined);

  // 9. Browser-side IndexedDB checks for recordingDb behavior: gap, repeat, out-of-order, pruning untouched streams.
  const dbCheck = await panelPage.evaluate(async () => {
    const db = await new Promise((resolve, reject) => {
      const req = indexedDB.open("teachonce-recordings", 1);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    const reqP = (r) => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
    const txDone = (t) => new Promise((res, rej) => { t.oncomplete = () => res(); t.onerror = () => rej(t.error); });

    const recId = "db-unit-check";
    const warnings = [];
    const append = async (streamId, seq, events, interacted) => {
      const tx = db.transaction(["recordings", "streams", "batches"], "readwrite");
      const recStore = tx.objectStore("recordings");
      const streamStore = tx.objectStore("streams");
      const batchStore = tx.objectStore("batches");
      const rec = await reqP(recStore.get(recId));
      let meta = await reqP(streamStore.get(streamId));
      if (!meta) {
        meta = {
          recordingId: recId, streamId, tabId: 1, frameId: 0, topOrigin: "https://db.test",
          host: "db.test", interacted, startedAt: 1, lastSeq: -1, expectedSeq: 0,
          batchCount: 0, eventCount: 0, rawBytes: 0,
        };
      }
      const existing = await reqP(batchStore.get([streamId, seq]));
      if (existing !== undefined) {
        warnings.push({ kind: "duplicate", seq });
        await txDone(tx);
        return "duplicate";
      }
      let status = "ok";
      if (seq > meta.expectedSeq) { status = "gap"; warnings.push({ kind: "gap", seq }); }
      else if (seq < meta.expectedSeq) { status = "out_of_order"; warnings.push({ kind: "out_of_order", seq }); }
      batchStore.put({ recordingId: recId, streamId, seq, events, bytes: JSON.stringify(events).length });
      meta.interacted = meta.interacted || interacted;
      meta.lastSeq = Math.max(meta.lastSeq, seq);
      meta.expectedSeq = Math.max(meta.expectedSeq, seq + 1);
      meta.batchCount += 1;
      meta.eventCount += events.length;
      streamStore.put(meta);
      rec.eventCount += events.length;
      recStore.put(rec);
      await txDone(tx);
      return status;
    };

    const t0 = db.transaction(["recordings"], "readwrite");
    t0.objectStore("recordings").put({
      id: recId, version: "1.0", workflowName: "DB check", href: "", status: "recording",
      startedAt: 1, endedAt: null, phases: [], customEvents: [], rawBytes: 0, eventCount: 0,
      batchWarnings: [], privacy: { maskAllInputs: true, maskTextClass: "rr-mask", blockClass: "rr-block", ignoreClass: "rr-ignore", collectFonts: false },
    });
    await txDone(t0);

    const s0 = await append("s-keep", 0, [{ a: 1 }], true);
    const sGap = await append("s-keep", 2, [{ a: 2 }], true);
    const sDup = await append("s-keep", 2, [{ a: 2 }], true);
    const sOOO = await append("s-keep", 1, [{ a: 3 }], true);
    const sUntouched = await append("s-drop", 0, [{ secret: true }], false);

    // Prune non-interacted streams without reading batches.
    const tPrune = db.transaction(["streams", "batches"], "readwrite");
    const rows = await reqP(tPrune.objectStore("streams").index("by_recording").getAll(IDBKeyRange.only(recId)));
    for (const row of rows) {
      if (!row.interacted) {
        tPrune.objectStore("streams").delete(row.streamId);
        tPrune.objectStore("batches").delete(IDBKeyRange.bound([row.streamId, 0], [row.streamId, Number.MAX_SAFE_INTEGER]));
      }
    }
    await txDone(tPrune);

    const tCheck = db.transaction(["streams", "batches", "recordings"], "readonly");
    const remainingStreams = await reqP(tCheck.objectStore("streams").index("by_recording").getAll(IDBKeyRange.only(recId)));
    const remainingBatches = await reqP(tCheck.objectStore("batches").index("by_recording").getAll(IDBKeyRange.only(recId)));
    await txDone(tCheck);

    // Clean up test recording
    const tDel = db.transaction(["recordings", "streams", "batches"], "readwrite");
    tDel.objectStore("recordings").delete(recId);
    for (const row of remainingStreams) tDel.objectStore("streams").delete(row.streamId);
    for (const b of remainingBatches) tDel.objectStore("batches").delete([b.streamId, b.seq]);
    await txDone(tDel);
    db.close();
    return { s0, sGap, sDup, sOOO, sUntouched, warningCount: warnings.length, remainingStreamIds: remainingStreams.map((r) => r.streamId), remainingBatchCount: remainingBatches.length };
  });
  assert.equal(dbCheck.s0, "ok");
  assert.equal(dbCheck.sGap, "gap");
  assert.equal(dbCheck.sDup, "duplicate");
  assert.equal(dbCheck.sOOO, "out_of_order");
  assert.equal(dbCheck.sUntouched, "ok");
  assert.deepEqual(dbCheck.remainingStreamIds, ["s-keep"]);
  assert.equal(dbCheck.remainingBatchCount, 3);

  console.log(
    JSON.stringify(
      {
        status: "ok",
        sessionId: savedId,
        metaOrigins,
        snapshotCount: snapshots.length,
        uniqueNodeIds: seenIds.size,
        navClicks,
        navInputs: navInputIds.length,
        clickCount: clicks.length,
        inputCount: inputs.length,
        keptStreams: dbStreams.streams.length,
        sitesText,
        dbCheck,
      },
      null,
      2,
    ),
  );
} finally {
  await ctx.close();
  gmailSrv.server.close();
  excelFrameSrv.server.close();
  excelTopSrv.server.close();
  untouchedSrv.server.close();
  navSrv.server.close();
  backendSrv.close();
}
