/*
 * End-to-end demo, driven the way a person drives it: every action is a real
 * click in the Chrome side panel or on the injected toolbar. Nothing uses the
 * dev message hook.
 *
 *   npm run build:extension
 *   npm run dev:dashboard        # another terminal — http://localhost:5173
 *   npx playwright install chromium   # once
 *   npm run demo:e2e             # optionally TARGET_URL=https://vi.wikipedia.org
 *
 * Screenshots -> scripts/out/.
 */
import { chromium } from "playwright";
import { mkdtempSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const EXT = join(here, "..", "packages", "extension", "dist");
const OUT = join(here, "out");
mkdirSync(OUT, { recursive: true });

const TARGET = process.env.TARGET_URL || "https://example.com";
const userDataDir = mkdtempSync(join(tmpdir(), "teachonce-e2e-"));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (...a) => console.log("•", ...a);

const ctx = await chromium.launchPersistentContext(userDataDir, {
  headless: false,
  viewport: { width: 1280, height: 820 },
  acceptDownloads: true,
  args: [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`],
});
log("chromium launched, extension:", EXT);

let sw = ctx.serviceWorkers()[0];
for (let i = 0; i < 30 && !sw; i++) {
  await sleep(400);
  sw = ctx.serviceWorkers()[0];
}
if (!sw) throw new Error("extension service worker not found — is dist/ built?");
const extId = new URL(sw.url()).host;
log("extension id:", extId);

// The page being taught. Close whatever Chromium opened on startup so exactly
// one recordable tab exists — otherwise the background may attach to that one.
for (const p of ctx.pages()) await p.close().catch(() => {});
const page = await ctx.newPage();
await page.goto(TARGET, { waitUntil: "domcontentloaded" });
await sleep(1200);
if (!page.url().startsWith(TARGET)) {
  throw new Error(`target tab is ${page.url()}, expected ${TARGET}`);
}
log("target tab:", page.url());

// The side panel. Chrome's real panel is not a tab, so render its page in one —
// it talks to the same background + chrome.storage.
const panel = await ctx.newPage();
await panel.setViewportSize({ width: 400, height: 820 });
await panel.goto(`chrome-extension://${extId}/src/sidepanel/index.html`);
await sleep(700);
await panel.screenshot({ path: join(OUT, "1-sidepanel-start.png") });
log("1. side panel — start view");

// --- real click: type a name, press Start recording ---
await panel.getByPlaceholder("e.g. Add a new team member").fill("Add a new team member");
await panel.getByRole("button", { name: /Start recording/i }).click();
await sleep(2000);

const startError = await panel.locator(".sp__error").textContent().catch(() => null);
if (startError) throw new Error("Start failed in the side panel: " + startError.trim());

await page.bringToFront();
await sleep(600);
// The overlay must be on the tab we opened, not some other tab.
if ((await page.locator("#teachonce-overlay-host").count()) === 0) {
  throw new Error("recorder overlay did not attach to " + page.url());
}
log("2. Start recording clicked — overlay attached to", page.url());

await page.screenshot({ path: join(OUT, "2-toolbar-recording.png") });
log("3. toolbar recording on the page");

// --- real clicks on the injected toolbar (inside the shadow root) ---
const bar = page.locator("#teachonce-overlay-host");
await bar.getByRole("button", { name: "Phase Cut" }).click();
await sleep(500);
await page.evaluate(() => {
  const h = document.querySelector("h1");
  if (h) h.textContent = "Opened the invite form (recorded)";
});
await bar.getByRole("button", { name: "Capture" }).click();
await sleep(1600);
await page.screenshot({ path: join(OUT, "3-toolbar-captured.png") });
log("4. Phase Cut + Capture clicked on the toolbar");

await panel.bringToFront();
await sleep(900);
await panel.screenshot({ path: join(OUT, "4-sidepanel-live.png") });
log("5. side panel — live phases");

// --- real click: Re-record on the selected phase, then cancel it ---
await panel.getByRole("button", { name: /Re-record/i }).first().click();
await sleep(900);
await page.bringToFront();
await sleep(400);
await page.screenshot({ path: join(OUT, "5-countdown.png") });
log("6. re-record countdown on the page");
await page.keyboard.press("Escape");
await sleep(600);

// --- real click: Stop, from the side panel ---
await panel.bringToFront();
await panel.getByRole("button", { name: /Stop recording/i }).click();
await sleep(1600);
await panel.screenshot({ path: join(OUT, "6-sidepanel-review.png") });
log("7. side panel — review / ready to send");

// --- real clicks: open each phase card so it counts as checked ---
const cards = panel.locator(".sp__cardSummary");
const cardCount = await cards.count();
for (let i = 0; i < cardCount; i++) {
  await cards.nth(i).click();
  await sleep(250);
}
await panel.screenshot({ path: join(OUT, "6b-sidepanel-ready.png") });
log(`7b. opened ${cardCount} phase cards — review complete`);

// --- real click: Done — Send ---
const dashPromise = ctx.waitForEvent("page", { timeout: 15000 }).catch(() => null);
await panel.getByRole("button", { name: /Done — Send/i }).click();
const dash = await dashPromise;
if (dash) {
  await dash.waitForLoadState("domcontentloaded").catch(() => {});
  await dash.setViewportSize({ width: 1280, height: 820 });
  await dash.waitForTimeout(2500);
  await dash.bringToFront();
  await dash.screenshot({ path: join(OUT, "7-dashboard.png"), fullPage: true });
  log("8. dashboard opened:", dash.url());
} else {
  log("8. no dashboard tab (is `npm run dev:dashboard` running?)");
}

const stored = await sw
  .evaluate(async () => {
    const v = await chrome.storage.local.get("teachonce:last-session");
    const s = v["teachonce:last-session"];
    return s
      ? { id: s.id, name: s.workflowName, events: s.events.length, phases: s.phases.map((p) => p.title), captures: s.captures.length }
      : null;
  })
  .catch((e) => ({ error: e.message }));
log("session in storage:", JSON.stringify(stored));

await ctx.close();
log("done — screenshots in scripts/out/");
