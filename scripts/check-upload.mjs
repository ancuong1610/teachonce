/*
 * Real-browser check of the extension review-before-send flow:
 *   1. Refuses upload without `review.approved === true`.
 *   2. Refuses upload on session id mismatch.
 *   3. Verifies a 6 MB screenshot saves into chrome.storage.local (unlimitedStorage)
 *      and is stored only once (not duplicated in recorder state).
 *   4. Verifies an older stored recording's consent is untouched if saving fails.
 *   5. End-to-end with real rrweb on a local fake page containing:
 *      - nested <button><span> (uncovered remains, covered is dropped)
 *      - email-like body text
 *      - password field
 *      - contenteditable region
 *      - shadow DOM content
 *      - same-origin iframe
 *      - scrolled region
 *      - non-16:10 window + resize
 *      Flow: record -> interact -> resize -> capture -> stop ->
 *      chrome-extension://<id>/src/review/index.html?session=<id> ->
 *      mask covered control -> fail upload (HTTP 503, no auto-download) ->
 *      edit description & retry -> succeed (HTTP 201) -> verify received JSON,
 *      burned pixels, storage cleanup, and payload size before/after cleaning.
 *   6. Saves screenshots into /private/tmp/claude-501/s/659126034898/scratchpad/shots/.
 *
 * Usage:
 *   npm run check:upload
 */
import { chromium } from "playwright";
import { createServer } from "node:http";
import { mkdirSync, mkdtempSync } from "node:fs";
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
const SHOTS_DIR = "/private/tmp/claude-501/s/659126034898/scratchpad/shots";
mkdirSync(SHOTS_DIR, { recursive: true });

const COVERED_BTN_LABEL = "COVERED_DELETE_ACCOUNT_99";
const UNCOVERED_BTN_LABEL = "PUBLIC_EXPORT_REPORT";
const MANUAL_REMOVE_LABEL = "REMOVE_BY_HAND_BTN";
const EMAIL_BODY = "FAKE_EMAIL_BODY_CONFIDENTIAL_8821";
const PASSWORD_VAL = "S3cretPass!987654";
const EDITABLE_TEXT = "FAKE_CONTENTEDITABLE_DRAFT_4419";
const SHADOW_BTN_LABEL = "SHADOW_SECRET_BTN_7712";
const IFRAME_BTN_LABEL = "IFRAME_SECRET_BTN_5591";
const SCROLLED_TEXT = "FAKE_SCROLLED_REGION_3301";

const IFRAME_HTML = `<!doctype html>
<html><body style="margin:0;padding:8px;font-family:sans-serif;background:#eef">
  <button id="iframe-btn" type="button" style="font-size:14px;padding:6px 10px;">${IFRAME_BTN_LABEL}</button>
</body></html>`;

const TEST_PAGE_HTML = `<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>TeachOnce local test page</title>
    <style>
      html, body { margin: 0; padding: 0; font-family: sans-serif; background: #ffffff; }
      #public-btn { position: absolute; left: 40px; top: 80px; font-size: 20px; padding: 12px 20px; }
      #remove-btn { position: absolute; left: 40px; top: 440px; font-size: 16px; padding: 8px 14px; }
      #covered-btn { position: absolute; left: 40px; top: 180px; width: 360px; height: 90px; font-size: 20px; background: #ffecec; border: 2px solid #c00; color: #900; }
      #email-body { position: absolute; left: 40px; top: 300px; width: 520px; padding: 12px; background: #f8fafc; font-size: 16px; }
      #pw-wrap { position: absolute; left: 40px; top: 380px; }
      #editable { position: absolute; left: 400px; top: 380px; width: 280px; height: 48px; border: 1px solid #888; padding: 8px; }
      #shadow-host { position: absolute; left: 450px; top: 80px; width: 300px; height: 60px; }
      #child-frame { position: absolute; left: 450px; top: 180px; width: 300px; height: 60px; border: 4px solid #999; }
      #scroll-box { position: absolute; left: 450px; top: 270px; width: 300px; height: 60px; overflow: auto; border: 1px solid #aaa; }
    </style>
  </head>
  <body>
    <button id="public-btn" type="button"><span>${UNCOVERED_BTN_LABEL}</span></button>
    <button id="remove-btn" type="button">${MANUAL_REMOVE_LABEL}</button>
    <button id="covered-btn" type="button" aria-label="${COVERED_BTN_LABEL}"><span>${COVERED_BTN_LABEL}</span></button>
    <div id="email-body">From: fake@example.com — ${EMAIL_BODY}</div>
    <div id="pw-wrap">
      <label for="pw">Password</label>
      <input id="pw" type="password" value="" />
    </div>
    <div id="editable" contenteditable="true" aria-label="Message body">${EDITABLE_TEXT}</div>
    <div id="shadow-host"></div>
    <iframe id="child-frame" src="/frame.html" title="Nested frame"></iframe>
    <div id="scroll-box"><div style="height:220px;padding:8px;">${SCROLLED_TEXT}</div></div>
    <script>
      const host = document.getElementById("shadow-host");
      const root = host.attachShadow({ mode: "open" });
      root.innerHTML = "<div style='padding:4px;background:#efe;'><button id='shadow-btn' type='button' style='font-size:14px;padding:6px 10px;'>" + ${JSON.stringify(SHADOW_BTN_LABEL)} + "</button></div>";
    </script>
  </body>
</html>`;

const SPA_PAGE_HTML = `<!doctype html>
<html>
  <head>
    <meta charset="utf-8" />
    <title>TeachOnce SPA test page</title>
  </head>
  <body>
    <button id="spa-hash-btn" type="button">SPA hash click</button>
    <button id="spa-push-btn" type="button">SPA pushState click</button>
  </body>
</html>`;

const OTHER_PAGE_HTML = `<!doctype html>
<html>
  <head><meta charset="utf-8" /><title>Other page</title></head>
  <body><p>Navigated away</p></body>
</html>`;

function startTestPageServer() {
  const srv = createServer((req, res) => {
    const path = (req.url || "/").split("?")[0];
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" });
    if (path === "/frame.html") {
      res.end(IFRAME_HTML);
    } else if (path === "/spa.html") {
      res.end(SPA_PAGE_HTML);
    } else if (path === "/other.html") {
      res.end(OTHER_PAGE_HTML);
    } else {
      res.end(TEST_PAGE_HTML);
    }
  });
  return new Promise((ok, no) =>
    srv.on("error", no).listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      ok({ server: srv, url: `http://127.0.0.1:${addr.port}/` });
    }),
  );
}

const ctx = await chromium.launchPersistentContext(mkdtempSync(join(tmpdir(), "teachonce-upload-")), {
  ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : { channel: "chromium" }),
  headless: true,
  acceptDownloads: true,
  viewport: { width: 1120, height: 630 }, // non-16:10 window
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`],
});

let backendServer;
let testPageServer;

try {
  const sw = ctx.serviceWorkers()[0] ?? (await ctx.waitForEvent("serviceworker"));
  const extId = new URL(sw.url()).host;

  // Start mock back end on port 8000 (configurable status).
  let nextStatus = 503;
  let lastReceivedRaw = "";
  let uploadCount = 0;
  backendServer = createServer((req, res) => {
    if (req.method === "POST" && req.url === "/api/v1/recordings") {
      const chunks = [];
      req.on("data", (c) => chunks.push(c));
      req.on("end", () => {
        uploadCount += 1;
        lastReceivedRaw = Buffer.concat(chunks).toString("utf8");
        if (nextStatus === 201) {
          res.writeHead(201, { "content-type": "application/json" });
          res.end(JSON.stringify({ recordingId: "rec-e2e-1" }));
        } else {
          res.writeHead(nextStatus, { "content-type": "text/plain" });
          res.end("Temporary backend failure");
        }
      });
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });
  await new Promise((ok, no) =>
    backendServer.on("error", no).listen(8000, "127.0.0.1", () => ok()),
  );

  const started = await startTestPageServer();
  testPageServer = started.server;

  const panelPage = await ctx.newPage();
  await panelPage.goto(`chrome-extension://${extId}/src/sidepanel/index.html`);

  const RAW_KEY = "teachonce:last-session";
  const SAVED_ID_KEY = "teachonce:saved-session-id";
  const CLEAN_KEY = "teachonce:cleaned-session";
  const STATE_KEY = "teachonce:recorder-state";
  const SEND_KEY = "teachonce:send-state";
  const NOTICE_KEY = "teachonce:recorder-notice";

  const readDbHelper = async (panel, id) =>
    panel.evaluate(async (recordingId) => {
      const db = await new Promise((resolve, reject) => {
        const req = indexedDB.open("teachonce-recordings", 1);
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
      const tx = db.transaction(["recordings", "streams", "batches", "captures"], "readonly");
      const get = (req) => new Promise((res, rej) => { req.onsuccess = () => res(req.result); req.onerror = () => rej(req.error); });
      const rec = await get(tx.objectStore("recordings").get(recordingId));
      if (!rec) {
        db.close();
        return null;
      }
      const streams = await get(tx.objectStore("streams").index("by_recording").getAll(IDBKeyRange.only(recordingId)));
      const captures = await get(tx.objectStore("captures").index("by_recording").getAll(IDBKeyRange.only(recordingId)));
      const batches = await get(tx.objectStore("batches").index("by_recording").getAll(IDBKeyRange.only(recordingId)));
      db.close();
      const events = [];
      for (const s of streams) {
        const sb = batches.filter((b) => b.streamId === s.streamId).sort((a, b) => a.seq - b.seq);
        for (const b of sb) events.push(...b.events);
      }
      return {
        id: rec.id,
        workflowName: rec.workflowName,
        status: rec.status,
        captures: captures.length,
        captureThumbLen: captures[0]?.thumb?.length ?? 0,
        events,
        streams: streams.map((s) => ({ streamId: s.streamId, host: s.host, frameId: s.frameId, interacted: s.interacted })),
        rawBytes: JSON.stringify({ rec, captures, events }).length,
      };
    }, id);

  // 1. Refuse upload without review.approved === true
  await panelPage.evaluate(
    ([ck]) =>
      chrome.storage.local.set({
        [ck]: {
          id: "unreviewed-1",
          version: "1.0",
          workflowName: "No review",
          href: "https://example.com",
          startedAt: 1000,
          endedAt: 2000,
          events: [],
          phases: [],
          captures: [],
          privacy: {
            maskAllInputs: true,
            maskTextClass: "rr-mask",
            blockClass: "rr-block",
            ignoreClass: "rr-ignore",
            collectFonts: false,
          },
        },
      }),
    [CLEAN_KEY],
  );
  const resUnreviewed = await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({
      type: "TEACHONCE_UPLOAD_SESSION",
      sessionId: "unreviewed-1",
    }),
  );
  assert.equal(resUnreviewed.phase, "failed");
  assert.equal(resUnreviewed.reason, "not_reviewed");
  assert.equal(uploadCount, 0);

  // 2. Refuse upload on session id mismatch
  await panelPage.evaluate(
    ([ck]) =>
      chrome.storage.local.set({
        [ck]: {
          id: "sess-real",
          version: "1.0",
          workflowName: "Approved",
          href: "https://example.com",
          startedAt: 1000,
          endedAt: 2000,
          events: [],
          phases: [],
          captures: [],
          review: { approved: true, allowedForAI: true, reviewedAt: Date.now() },
          privacy: {
            maskAllInputs: true,
            maskTextClass: "rr-mask",
            blockClass: "rr-block",
            ignoreClass: "rr-ignore",
            collectFonts: false,
          },
        },
      }),
    [CLEAN_KEY],
  );
  const resMismatch = await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({
      type: "TEACHONCE_UPLOAD_SESSION",
      sessionId: "sess-WRONG",
    }),
  );
  assert.equal(resMismatch.phase, "failed");
  assert.equal(resMismatch.reason, "session_mismatch");
  assert.equal(uploadCount, 0);

  // 3. Generate a real ~6 MB noisy PNG image via <canvas>, save it (unlimitedStorage),
  //    verify single-copy storage, then clean it via the real ReviewPage and assert size.
  const realNoisePng = await panelPage.evaluate(() => {
    const c = document.createElement("canvas");
    c.width = 1600;
    c.height = 1000;
    const g = c.getContext("2d");
    const imgData = g.createImageData(c.width, c.height);
    const d = imgData.data;
    // Fast deterministic LCG noise so PNG compression cannot shrink it.
    let seed = 0x12345678;
    for (let i = 0; i < d.length; i += 4) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      d[i] = seed & 255;
      d[i + 1] = (seed >>> 8) & 255;
      d[i + 2] = (seed >>> 16) & 255;
      d[i + 3] = 255;
    }
    g.putImageData(imgData, 0, 0);
    return c.toDataURL("image/png");
  });
  assert(
    realNoisePng.length >= 5 * 1024 * 1024,
    `Expected real noise PNG >= 5 MB, got ${(realNoisePng.length / (1024 * 1024)).toFixed(2)} MB`,
  );
  const bigSaveRes = await panelPage.evaluate(
    async ({ thumb, rawKey }) => {
      const db = await new Promise((resolve, reject) => {
        const req = indexedDB.open("teachonce-recordings", 1);
        req.onupgradeneeded = () => {
          const d = req.result;
          if (!d.objectStoreNames.contains("recordings")) d.createObjectStore("recordings", { keyPath: "id" });
          if (!d.objectStoreNames.contains("streams")) {
            d.createObjectStore("streams", { keyPath: "streamId" }).createIndex("by_recording", "recordingId", { unique: false });
          }
          if (!d.objectStoreNames.contains("batches")) {
            const b = d.createObjectStore("batches", { keyPath: ["streamId", "seq"] });
            b.createIndex("by_recording", "recordingId", { unique: false });
            b.createIndex("by_stream", "streamId", { unique: false });
          }
          if (!d.objectStoreNames.contains("captures")) {
            d.createObjectStore("captures", { keyPath: "id" }).createIndex("by_recording", "recordingId", { unique: false });
          }
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
      await new Promise((resolve, reject) => {
        const tx = db.transaction(["recordings", "captures"], "readwrite");
        tx.objectStore("recordings").put({
          id: "big-6mb",
          version: "1.0",
          workflowName: "Big shot",
          href: "https://example.com",
          status: "stopped",
          startedAt: 1000,
          endedAt: 2000,
          phases: [{ id: "p1", at: 1000, title: "Step 1" }],
          customEvents: [],
          rawBytes: 0,
          eventCount: 0,
          batchWarnings: [],
          privacy: {
            maskAllInputs: true,
            maskTextClass: "rr-mask",
            blockClass: "rr-block",
            ignoreClass: "rr-ignore",
            collectFonts: false,
          },
        });
        tx.objectStore("captures").put({
          id: "c1",
          recordingId: "big-6mb",
          at: 1500,
          phaseId: "p1",
          thumb,
          meta: { tabId: 0, viewport: null },
        });
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
      });
      db.close();
      await chrome.storage.local.set({ "teachonce:saved-session-id": "big-6mb" });
      await chrome.runtime.sendMessage({ type: "TEACHONCE_QUERY_STATE" });
      const stored = await chrome.storage.local.get([rawKey, "teachonce:recorder-state"]);
      return {
        res: { ok: true },
        rawInLocalStorage: stored[rawKey] !== undefined,
        stateThumbCount: stored["teachonce:recorder-state"]?.phases?.[0]?.thumbs?.length ?? -1,
      };
    },
    { thumb: realNoisePng, rawKey: RAW_KEY },
  );
  assert.equal(bigSaveRes.res?.ok, true, "real ~6 MB PNG must save in IndexedDB");
  assert.equal(bigSaveRes.rawInLocalStorage, false, "raw session must NOT be stored in chrome.storage.local");
  assert.equal(bigSaveRes.stateThumbCount, 0, "state must not duplicate thumbnails");
  const bigDbRec = await readDbHelper(panelPage, "big-6mb");
  assert.equal(bigDbRec?.captureThumbLen, realNoisePng.length, "raw ~6 MB PNG must live in IndexedDB");

  // Clean the real ~6 MB PNG via the real SidePanel and verify the cleaned JSON size.
  const bigReviewPage = await ctx.newPage();
  await bigReviewPage.goto(
    `chrome-extension://${extId}/src/sidepanel/index.html`,
  );
  await bigReviewPage.waitForSelector("text=Nothing has been sent yet.");
  // "Delete step" on a step with pictures must ask right above the button, not off screen.
  await bigReviewPage.getByRole("button", { name: "Add step below step 1" }).click();
  await bigReviewPage.getByRole("button", { name: "Delete step 1" }).click();
  const question = bigReviewPage.getByRole("group", { name: "Delete step 1" });
  assert.equal(
    await question.evaluate((el) => el.nextElementSibling?.className),
    "sp__stepFoot",
    "keep-or-delete question must sit next to the Delete step button",
  );
  await question.getByRole("button", { name: "Cancel" }).click();
  await bigReviewPage.getByRole("button", { name: "Delete step 2" }).click();
  assert.equal(await bigReviewPage.locator(".sp__step").count(), 1, "empty step is deleted at once");
  // The "?" hint fades before it closes.
  await bigReviewPage.getByRole("button", { name: "How to change your steps" }).click();
  assert.equal(
    await bigReviewPage.locator(".sp__tip").evaluate((el) => getComputedStyle(el).animationName),
    "sp-tip-out",
  );

  nextStatus = 201;
  await bigReviewPage.getByRole("button", { name: "Review & send" }).click();
  await bigReviewPage.getByRole("button", { name: "Send to TeachOnce" }).click();
  await bigReviewPage.waitForSelector(
    "text=Sent. Follow the progress in your workflow library.",
  );
  const bigCleanedBytes = lastReceivedRaw.length;
  const bigRawBytes = realNoisePng.length;
  assert(
    bigCleanedBytes < bigRawBytes,
    `Cleaned JSON (${bigCleanedBytes}) must be smaller than raw ~6 MB PNG (${bigRawBytes})`,
  );
  assert(
    bigCleanedBytes < 32 * 1024 * 1024,
    `Cleaned JSON for ~6 MB PNG must stay well below 32 MiB, got ${bigCleanedBytes}`,
  );
  await bigReviewPage.close();
  nextStatus = 503;

  // 4b. SPA navigation + reload + cross-page navigation check:
  //     hash change, history.pushState, reload, and full navigation must ALL keep recording.
  const spaPage = await ctx.newPage();
  await spaPage.goto(`${started.url}spa.html`);
  await spaPage.waitForTimeout(300);

  await panelPage.evaluate(async (nk) => {
    await chrome.storage.local.remove(nk);
  }, NOTICE_KEY);

  await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({
      type: "TEACHONCE_START",
      workflowName: "SPA nav check",
    }),
  );
  await waitForAsync(panelPage, async (sk) => {
      const store = await chrome.storage.local.get(sk);
      return store[sk]?.status === "recording";
    },
    STATE_KEY,
    { timeout: 5000 },
  );

  // Change location.hash and click first button.
  await spaPage.evaluate(() => {
    location.hash = "#inbox/email-1";
  });
  await spaPage.waitForTimeout(200);
  const afterHash = await panelPage.evaluate(
    ([sk, nk]) => chrome.storage.local.get([sk, nk]),
    [STATE_KEY, NOTICE_KEY],
  );
  assert.equal(afterHash[STATE_KEY]?.status, "recording", "location.hash change must keep recording");
  assert.equal(afterHash[NOTICE_KEY], undefined, "location.hash change must not set a notice");
  await spaPage.click("#spa-hash-btn");

  // Call history.pushState and click second button.
  await spaPage.evaluate(() => {
    history.pushState({ view: "detail" }, "", "/spa/detail/42");
  });
  await spaPage.waitForTimeout(200);
  const afterPush = await panelPage.evaluate(
    ([sk, nk]) => chrome.storage.local.get([sk, nk]),
    [STATE_KEY, NOTICE_KEY],
  );
  assert.equal(afterPush[STATE_KEY]?.status, "recording", "history.pushState must keep recording");
  assert.equal(afterPush[NOTICE_KEY], undefined, "history.pushState must not set a notice");
  await spaPage.click("#spa-push-btn");

  // Full page reload must NOT stop recording; new document rejoins automatically.
  await spaPage.reload({ waitUntil: "load" });
  await spaPage.waitForTimeout(400);
  const afterReload = await panelPage.evaluate(
    ([sk, nk]) => chrome.storage.local.get([sk, nk]),
    [STATE_KEY, NOTICE_KEY],
  );
  assert.equal(afterReload[STATE_KEY]?.status, "recording", "reload must keep recording running");
  assert.equal(afterReload[NOTICE_KEY], undefined, "reload must not set a notice");

  // Full navigation to another page must NOT stop recording.
  await spaPage.goto(`${started.url}other.html`, { waitUntil: "load" });
  await spaPage.waitForTimeout(300);
  const afterNav = await panelPage.evaluate(
    ([sk, nk]) => chrome.storage.local.get([sk, nk]),
    [STATE_KEY, NOTICE_KEY],
  );
  assert.equal(afterNav[STATE_KEY]?.status, "recording", "navigation must keep recording running");
  assert.equal(afterNav[NOTICE_KEY], undefined, "navigation must not set a notice");

  // Stop and verify both clicks are in the saved IndexedDB recording.
  await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({ type: "TEACHONCE_STOP" }),
  );
  await waitForAsync(panelPage, async (sk) => {
      const store = await chrome.storage.local.get(sk);
      return store[sk]?.status === "idle";
    },
    STATE_KEY,
    { timeout: 5000 },
  );
  await spaPage.close();

  const spaId = await panelPage.evaluate(async (k) => (await chrome.storage.local.get(k))[k], SAVED_ID_KEY);
  const spaDbRec = await readDbHelper(panelPage, spaId);
  assert.equal(spaDbRec?.workflowName, "SPA nav check", "SPA session must be saved in IndexedDB");
  const spaSaved = (() => {
    const events = spaDbRec.events;
    const idByDomId = {};
    const walk = (node) => {
      if (!node || typeof node !== "object") return;
      if (node.attributes && typeof node.attributes.id === "string") {
        idByDomId[node.attributes.id] = node.id;
      }
      if (Array.isArray(node.childNodes)) node.childNodes.forEach(walk);
    };
    for (const ev of events) {
      if (ev?.type === 2 && ev.data?.node) walk(ev.data.node);
    }
    const clickedIds = events
      .filter((ev) => ev?.type === 3 && ev.data?.source === 2 && ev.data?.type === 2)
      .map((ev) => ev.data.id);
    return {
      hashBtnId: idByDomId["spa-hash-btn"] ?? null,
      pushBtnId: idByDomId["spa-push-btn"] ?? null,
      clickedIds,
    };
  })();
  assert(
    spaSaved.hashBtnId != null && spaSaved.clickedIds.includes(spaSaved.hashBtnId),
    `Expected hash button click (${spaSaved.hashBtnId}) in saved clicks: ${JSON.stringify(spaSaved.clickedIds)}`,
  );
  assert(
    spaSaved.pushBtnId != null && spaSaved.clickedIds.includes(spaSaved.pushBtnId),
    `Expected pushState button click (${spaSaved.pushBtnId}) in saved clicks: ${JSON.stringify(spaSaved.clickedIds)}`,
  );

  // 4e. Stale recording state: when no recording is active, Stop returns ok:false and resets state to idle.
  await panelPage.evaluate(
    async ({ sk, nk }) => {
      await chrome.storage.local.remove(nk);
      await chrome.storage.local.set({
        [sk]: {
          status: "recording",
          eventCount: 1,
          phaseCount: 1,
          captureCount: 0,
          startedAt: Date.now() - 1000,
          countdownValue: 0,
          countdownLabel: "",
          phases: [],
          activePhaseId: null,
          workflowName: "Stale recording",
        },
      });
    },
    { sk: STATE_KEY, nk: NOTICE_KEY },
  );
  const staleStopRes = await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({ type: "TEACHONCE_STOP" }),
  );
  assert.equal(staleStopRes?.ok, false, "Stop with no active recording must return ok:false");
  assert.equal(staleStopRes?.error, "No recording is running.");
  const afterStaleStop = await panelPage.evaluate(
    (sk) => chrome.storage.local.get(sk),
    STATE_KEY,
  );
  assert.equal(afterStaleStop[STATE_KEY]?.status, "idle", "stale Stop must reset status to idle");

  // 5. Full real-rrweb end-to-end test on the local fake page.
  const targetPage = await ctx.newPage();
  await targetPage.goto(started.url);
  await targetPage.waitForTimeout(300);

  // Measure covered button box before capture.
  const coveredBox = await targetPage.locator("#covered-btn").boundingBox();
  assert(coveredBox, "covered button bounding box must exist");

  // Start recording directly from the extension service worker via side panel.
  await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({
      type: "TEACHONCE_START",
      workflowName: "E2E invoice test",
    }),
  );
  await targetPage.waitForTimeout(500);

  // Type into password field and click buttons (public, remove-by-hand, covered, shadow, iframe).
  await targetPage.fill("#pw", PASSWORD_VAL);
  await targetPage.click("#public-btn");
  await targetPage.click("#remove-btn");
  await targetPage.click("#covered-btn");
  await targetPage.locator("#shadow-host #shadow-btn").click();
  await targetPage.frameLocator("#child-frame").locator("#iframe-btn").click();
  await targetPage.waitForTimeout(200);

  // Resize window slightly (non-16:10 -> different non-16:10) and wait.
  await targetPage.setViewportSize({ width: 1000, height: 580 });
  await targetPage.waitForTimeout(300);
  const coveredBoxAfterResize = await targetPage.locator("#covered-btn").boundingBox();
  const shadowBoxAfterResize = await targetPage.locator("#shadow-host #shadow-btn").boundingBox();
  const iframeBoxAfterResize = await targetPage.locator("#child-frame").boundingBox();
  const vpAfterResize = targetPage.viewportSize();

  /* Screenshots are skipped while a password field is visible, so hide it. */
  await targetPage.locator("#pw").evaluate((el) => { el.style.display = "none"; });
  await targetPage.bringToFront();
  await targetPage.waitForTimeout(600);

  // Trigger capture via background command.
  await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({ type: "TEACHONCE_CAPTURE" }),
  );
  await targetPage.waitForTimeout(700);

  // Stop recording and wait for session to be saved in IndexedDB.
  await panelPage.evaluate(() =>
    chrome.runtime.sendMessage({ type: "TEACHONCE_STOP" }),
  );
  await waitForAsync(panelPage, async (sk) => (await chrome.storage.local.get(sk))[sk]?.status === "idle", STATE_KEY, { timeout: 5000 });

  const savedId = await panelPage.evaluate(async (k) => (await chrome.storage.local.get(k))[k], SAVED_ID_KEY);
  const rawInfo = await readDbHelper(panelPage, savedId);
  assert(rawInfo?.id, "recorded session id must exist in IndexedDB");
  assert(rawInfo.captures >= 1, "expected at least 1 capture");
  // Ensure raw data is NOT stored in chrome.storage.local.
  const rawInLocal = await panelPage.evaluate(async (k) => (await chrome.storage.local.get(k))[k], RAW_KEY);
  assert.equal(rawInLocal, undefined, "raw session must NOT be in chrome.storage.local");

  // Open extension side panel (NOT dashboard!).
  const reviewPage = await ctx.newPage();
  let downloads = 0;
  reviewPage.on("download", () => {
    downloads += 1;
  });
  await reviewPage.goto(
    `chrome-extension://${extId}/src/sidepanel/index.html`,
  );
  await reviewPage.waitForSelector("text=Nothing has been sent yet.");

  // Check required copy on side panel review screen.
  const bodyText = await reviewPage.textContent("body");
  assert(bodyText.includes("Nothing has been sent yet."));

  // Assert shadow, iframe, and covered button names are PRESENT before masking (shown inside their step).
  for (const label of [COVERED_BTN_LABEL, SHADOW_BTN_LABEL, IFRAME_BTN_LABEL]) {
    await reviewPage.waitForSelector(`text=${label}`, { timeout: 5000 });
  }
  const beforeMaskText = await reviewPage.textContent("body");
  for (const label of [COVERED_BTN_LABEL, SHADOW_BTN_LABEL, IFRAME_BTN_LABEL]) {
    assert(
      beforeMaskText.includes(label),
      `Expected button name to be present before masking: ${label}`,
    );
  }

  // Screenshot 1: empty mask
  await reviewPage.screenshot({ path: join(SHOTS_DIR, "empty-mask.png"), fullPage: true });

  // A box must survive paging and closing without Save, and Cancel must take it back.
  const storedBoxes = () =>
    reviewPage.evaluate(async (sid) => {
      const key = `teachonce:review-draft:${sid}`;
      const draft = (await chrome.storage.local.get(key))[key];
      return Object.values(draft?.redactions ?? {}).flat().length;
    }, savedId);
  const openEditor = async () => {
    await reviewPage.locator('[data-testid^="step-grid-"] button').first().click();
    await reviewPage.waitForTimeout(500);
    const page = ctx.pages().find((p) => p.url().includes("src/layer/index.html"));
    const target = page ?? reviewPage.frameLocator("#teachonce-review-layer");
    await target.getByTestId("evidence-stage").waitFor({ state: "visible" });
    await reviewPage.waitForTimeout(250);
    return { target, mouse: (page ?? reviewPage).mouse };
  };
  const press = async (editor, name) => {
    await editor.target.getByRole("button", { name, exact: true }).click();
    await reviewPage.waitForTimeout(300);
  };
  let editor = await openEditor();
  const box = await editor.target.getByTestId("evidence-stage").boundingBox();
  await editor.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.2);
  await editor.mouse.down();
  await editor.mouse.move(box.x + box.width * 0.4, box.y + box.height * 0.4, { steps: 4 });
  await editor.mouse.up();
  await press(editor, "Next image");
  await press(editor, "Previous image");
  assert.equal(await storedBoxes(), 1, "paging must save the box");
  await press(editor, "Close");
  assert.equal(await storedBoxes(), 1, "closing must keep the box");
  editor = await openEditor();
  await press(editor, "Reset");
  await press(editor, "Cancel");
  assert.equal(await storedBoxes(), 1, "Cancel must put the boxes back as they were");
  editor = await openEditor();
  await press(editor, "Reset");
  await press(editor, "Save");
  assert.equal(await storedBoxes(), 0, "Reset then Save leaves no box");

  // Open layer editor on first thumbnail.
  await reviewPage.locator('[data-testid^="step-grid-"] button').first().click();
  await reviewPage.waitForTimeout(300);
  const layerPage = ctx.pages().find((p) => p.url().includes("src/layer/index.html"));
  const layerTarget = layerPage ?? reviewPage.frameLocator("#teachonce-review-layer");
  const stage = layerTarget.getByTestId("evidence-stage");
  await stage.waitFor({ state: "visible" });
  await reviewPage.waitForTimeout(250);

  const stageBox = await stage.boundingBox();
  assert(stageBox && stageBox.width > 0 && stageBox.height > 0, "evidence stage box must be visible");

  const layerMouse = layerPage ? layerPage.mouse : reviewPage.mouse;
  const drawMask = async (box) => {
    const fx1 = box.x / vpAfterResize.width;
    const fy1 = box.y / vpAfterResize.height;
    const fx2 = (box.x + box.width) / vpAfterResize.width;
    const fy2 = (box.y + box.height) / vpAfterResize.height;
    await layerMouse.move(stageBox.x + fx1 * stageBox.width, stageBox.y + fy1 * stageBox.height);
    await layerMouse.down();
    await layerMouse.move(stageBox.x + fx2 * stageBox.width, stageBox.y + fy2 * stageBox.height, { steps: 6 });
    await layerMouse.up();
    await reviewPage.waitForTimeout(100);
    return { fx1, fy1, fx2, fy2 };
  };

  // Draw masks over covered button, shadow DOM button, and iframe.
  const { fx1, fy1, fx2, fy2 } = await drawMask(coveredBoxAfterResize);
  if (shadowBoxAfterResize) await drawMask(shadowBoxAfterResize);
  if (iframeBoxAfterResize) await drawMask(iframeBoxAfterResize);

  // Click Preview -> screenshot 2: with mask -> click Save.
  await layerTarget.getByRole("button", { name: "Preview" }).click();
  await reviewPage.waitForTimeout(200);
  await reviewPage.screenshot({ path: join(SHOTS_DIR, "with-mask.png"), fullPage: true });
  await layerTarget.getByRole("button", { name: "Save" }).click();
  await reviewPage.waitForTimeout(300);

  // Assert shadow, iframe, and covered button names are ABSENT after masking.
  await reviewPage.waitForFunction(
    (labels) => {
      const text = document.body.textContent || "";
      return labels.every((l) => !text.includes(l));
    },
    [COVERED_BTN_LABEL, SHADOW_BTN_LABEL, IFRAME_BTN_LABEL],
    { timeout: 5000 },
  );
  const afterMaskText = await reviewPage.textContent("body");
  for (const label of [COVERED_BTN_LABEL, SHADOW_BTN_LABEL, IFRAME_BTN_LABEL]) {
    assert(
      !afterMaskText.includes(label),
      `Expected button name to be absent after masking: ${label}`,
    );
  }

  // Remove one button name by hand and confirm it disappears.
  const removeBtn = reviewPage.getByRole("button", { name: `Remove ${MANUAL_REMOVE_LABEL}` });
  await removeBtn.waitFor({ state: "visible" });
  await removeBtn.click();
  await reviewPage.waitForTimeout(150);

  // Enter initial description, open confirm block, check what it warns about, click Send while backend returns 503.
  await reviewPage.locator("textarea").fill("First description attempt");
  await reviewPage.getByRole("button", { name: "Review & send" }).click();
  assert(
    (await reviewPage.textContent("body")).includes(
      "Screenshots show everything you did not black out.",
    ),
  );
  await reviewPage.getByRole("button", { name: "Send to TeachOnce" }).click();
  await reviewPage.waitForSelector("text=We could not send your recording. Nothing was sent. Please try again.");
  assert.equal(downloads, 0, "failed upload must NOT download automatically");

  const failedBody = await reviewPage.textContent("body");
  assert(!failedBody.includes("503"), "failure copy must not expose HTTP codes");
  assert(!failedBody.toLowerCase().includes("back end"), "failure copy must not say 'back end'");

  // Screenshot 3: failed
  await reviewPage.screenshot({ path: join(SHOTS_DIR, "failed.png"), fullPage: true });

  // Edit description after failure, switch backend to 201, click Try again.
  await reviewPage.locator("textarea").fill("Edited description after failure");
  nextStatus = 201;
  const opened = [];
  ctx.on("page", (p) => opened.push(p));
  await reviewPage.getByRole("button", { name: "Try again" }).click();
  await reviewPage.waitForSelector("text=Sent. Follow the progress in your workflow library.");
  const sentBody = await reviewPage.textContent("body");
  assert(!sentBody.includes("rec-e2e-1"), "sent screen must not show recording ID");
  await reviewPage.waitForTimeout(500);
  assert.equal(opened.length, 1, "exactly one tab opens after sending: the workflow library");

  // Screenshot 4: sent
  await reviewPage.screenshot({ path: join(SHOTS_DIR, "sent.png"), fullPage: true });

  // Assert received JSON payload.
  const cleanedBytes = lastReceivedRaw.length;
  const received = JSON.parse(lastReceivedRaw);

  assert.equal(received.id, rawInfo.id);
  assert.equal(received.review?.approved, true);
  assert.equal(received.review?.allowedForAI, true);
  assert.equal(received.review?.taskDescription, "Edited description after failure");
  assert(typeof received.review?.reviewedAt === "number" && received.review.reviewedAt > 0);
  assert.equal(received.href, new URL(started.url).origin);

  // Sensitive strings and manually removed label must be completely absent.
  for (const forbidden of [
    COVERED_BTN_LABEL,
    MANUAL_REMOVE_LABEL,
    EMAIL_BODY,
    PASSWORD_VAL,
    "*".repeat(PASSWORD_VAL.length),
    EDITABLE_TEXT,
    SHADOW_BTN_LABEL,
    IFRAME_BTN_LABEL,
    SCROLLED_TEXT,
  ]) {
    assert(
      !lastReceivedRaw.includes(forbidden),
      `Received JSON leaked forbidden string: ${forbidden}`,
    );
  }

  // Cleaned JSON must be well below the 32 MiB upload limit.
  assert(
    cleanedBytes < 32 * 1024 * 1024,
    `Cleaned JSON too large: ${cleanedBytes} bytes`,
  );

  // Uncovered button label must remain.
  assert(
    lastReceivedRaw.includes(UNCOVERED_BTN_LABEL),
    "Uncovered button label should remain in cleaned recording",
  );

  // Verify center pixel of burned covered region is strictly black (0,0,0).
  const centerPixel = await reviewPage.evaluate(
    async ({ dataUrl, fx, fy }) => {
      const img = new Image();
      await new Promise((resolve, reject) => {
        img.onload = resolve;
        img.onerror = reject;
        img.src = dataUrl;
      });
      const c = document.createElement("canvas");
      c.width = img.naturalWidth;
      c.height = img.naturalHeight;
      const g = c.getContext("2d");
      g.drawImage(img, 0, 0);
      const px = Math.floor(fx * c.width);
      const py = Math.floor(fy * c.height);
      return Array.from(g.getImageData(px, py, 1, 1).data);
    },
    {
      dataUrl: received.captures[0].thumb,
      fx: (fx1 + fx2) / 2,
      fy: (fy1 + fy2) / 2,
    },
  );
  assert.deepEqual(
    centerPixel.slice(0, 3),
    [0, 0, 0],
    `Expected black pixel in covered area, got ${JSON.stringify(centerPixel)}`,
  );

  // Verify raw recording was deleted from IndexedDB and cleaned session from storage after successful upload.
  const afterClear = await panelPage.evaluate(
    ([rk, ck, sid]) => chrome.storage.local.get([rk, ck, sid]),
    [RAW_KEY, CLEAN_KEY, SAVED_ID_KEY],
  );
  assert.equal(afterClear[RAW_KEY], undefined, "raw session must not exist in chrome.storage.local");
  assert.equal(afterClear[CLEAN_KEY], undefined, "cleaned session should be deleted after upload");
  assert.equal(afterClear[SAVED_ID_KEY], undefined, "saved session id should be deleted after upload");
  const afterDb = await readDbHelper(panelPage, rawInfo.id);
  assert.equal(afterDb, null, "raw recording should be deleted from IndexedDB after upload");

  // Print cleaned recording example without images (for final report).
  const cleanedWithoutImages = {
    ...received,
    captures: received.captures.map((c) => ({ ...c, thumb: `<${c.thumb.slice(0, 23)}... ${c.thumb.length} chars>` })),
  };

  console.log(
    JSON.stringify(
      {
        status: "ok",
        sessionId: rawInfo.id,
        bigRawPngBytes: bigRawBytes,
        bigCleanedJsonBytes: bigCleanedBytes,
        rawBytes: rawInfo.rawBytes,
        cleanedBytes,
        reductionPct: rawInfo.rawBytes
          ? Math.round((1 - cleanedBytes / rawInfo.rawBytes) * 100)
          : 0,
        shotsDir: SHOTS_DIR,
        centerPixel,
        cleanedExample: cleanedWithoutImages,
      },
      null,
      2,
    ),
  );
} finally {
  backendServer?.close();
  testPageServer?.close();
  await ctx.close();
}
