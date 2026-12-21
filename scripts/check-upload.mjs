/*
 * Real-browser check of "Done - Send" with a recording larger than 2 MB.
 *   npm run build:extension && node scripts/check-upload.mjs
 * Port 8000 must be free: the check runs its own stand-in back end there.
 */
import { chromium } from "playwright";
import { createServer } from "node:http";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const EXT = join(dirname(fileURLToPath(import.meta.url)), "..", "packages", "extension", "dist");
const ctx = await chromium.launchPersistentContext(mkdtempSync(join(tmpdir(), "teachonce-upload-")), {
  ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : { channel: "chromium" }),
  headless: true,
  acceptDownloads: true,
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`],
});
let server;
try {
  const sw = ctx.serviceWorkers()[0] ?? (await ctx.waitForEvent("serviceworker"));
  const id = new URL(sw.url()).host;
  const page = await ctx.newPage();
  await page.goto(`chrome-extension://${id}/src/sidepanel/index.html`);
  const key = "teachonce:last-session"; // SESSION_STORAGE_KEY in src/config.ts
  await page.evaluate(
    ([k]) =>
      chrome.storage.local.set({
        [k]: { id: "big", version: "1.0", workflowName: "check", href: "https://example.com", startedAt: 1, endedAt: 2, events: [], phases: [], captures: [{ id: "c", at: 1, phaseId: "p", thumb: "x".repeat(5_000_000) }], privacy: {} },
      }),
    [key],
  );
  const send = () => page.evaluate(() => chrome.runtime.sendMessage({ type: "TEACHONCE_UPLOAD_SESSION" }));

  const down = await send();
  assert.equal(down.phase, "sent");
  assert.equal(down.outcome.kind, "fallback");
  const file = await page.evaluate(async () => (await chrome.downloads.search({ limit: 1, orderBy: ["-startTime"] }))[0]);
  assert.equal(file.state, "complete");
  assert.ok(file.fileSize > 5_000_000, `file size ${file.fileSize}`);
  console.log("back end down: saved a file of", file.fileSize, "bytes");

  let got = 0;
  server = createServer((req, res) => {
    req.on("data", (d) => (got += d.length));
    req.on("end", () => {
      res.writeHead(201, { "content-type": "application/json" });
      res.end(JSON.stringify({ recordingId: "rec-1" }));
    });
  });
  await new Promise((ok, no) => server.on("error", no).listen(8000, "127.0.0.1", ok));
  const up = await send();
  assert.deepEqual(up.outcome, { kind: "uploaded", recordingId: "rec-1" });
  assert.ok(got > 5_000_000);
  console.log("back end up: received", got, "bytes");
} finally {
  server?.close();
  await ctx.close();
}
