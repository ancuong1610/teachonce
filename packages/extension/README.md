# @teachonce/extension

The **TeachOnce Recorder** — a Chrome/Edge MV3 extension. It anchors a compact
toolbar to the top of whatever tab the user is on, captures the task as a
redacted [rrweb](https://github.com/rrweb-io/rrweb) session, and shows the phases
live in the **Chrome side panel**. From the side panel the user renames phases,
re-records any of them, and sends the result to the dashboard.

An extension (not a dashboard page) because rrweb only records the page its
script runs in — a content script on `<all_urls>` is what lets us record
third-party sites like Outlook or Google Sheets.

Built from the Figma refs in `design/` (01 Live Recording Toolbar, 02 Phase
Review Side Panel, 03 Re-record Countdown).

## Commands

```bash
npm run build --workspace @teachonce/extension   # -> packages/extension/dist
npm run dev --workspace @teachonce/extension      # crxjs dev server on :5174
npm run typecheck --workspace @teachonce/extension
```

## Load it in Chrome

1. `npm run build --workspace @teachonce/extension`
2. `chrome://extensions` → enable **Developer mode** → **Load unpacked** →
   select `packages/extension/dist`
3. Click the **TeachOnce** toolbar icon → the **side panel** opens. Name the
   task, **Start recording**. A compact toolbar anchors to the top of the tab.
4. Work through the task. **Phase Cut** starts a new phase; **Capture** saves a
   redacted screenshot; the side panel lists phases as you go — **Rename** or
   **Re-record** (with a `3…2…1` countdown, `Esc` to cancel) any of them.
5. **Stop** ends the recording. In the side panel, **Done — Send N phases**
   downloads `teachonce-session-<id>.json` and opens the dashboard.

For `dev` mode, after `npm run dev` load the `dist` folder the same way — crxjs
hot-reloads it.

## Automated end-to-end demo

Drives the real packed extension in Chromium (record → phase cut → capture →
stop → dashboard handoff) and writes screenshots to `scripts/out/`:

```bash
npm run build:extension
npm run dev:dashboard            # separate terminal — http://localhost:5173
npx playwright install chromium  # once
npm run demo:e2e                 # optional: TARGET_URL=https://mail.google.com npm run demo:e2e
```

## Dev harness (no extension install)

`npm run dev` then open <http://localhost:5174/harness.html#teachonce-autostart>
— renders the real overlay component in a normal page with a mocked `chrome` API.
Buttons top-right drive it.

## Layout

```
manifest.config.ts     MV3 manifest (crxjs defineManifest) — side_panel, no popup
src/
  background.ts         service worker: recording tab, screenshots, state mirror, message routing
  config.ts             DASHBOARD_URL + storage keys
  content/
    main.tsx            per-page entry: top toolbar everywhere, handoff bridge on the dashboard
    Overlay.tsx          the top toolbar + re-record countdown; owns SessionRecorder
    overlay.css          self-contained styles (no host-page bleed)
    handoff-bridge.ts    on the dashboard origin: postMessage the stored session into the page
  sidepanel/             the Chrome side panel — Start, Review phases, Rename / Re-record, Send
public/icons/            action icons
dev/harness.tsx          standalone dev harness (see above)
```

`SessionRecorder`, `Icon`, types and messaging live in
[`@teachonce/shared`](../shared).

## Privacy

`SessionRecorder` applies the defaults from the repo `CLAUDE.md` and does not
weaken them: `maskAllInputs`, `maskTextClass: rr-mask`, `blockClass: rr-block`,
`ignoreClass: rr-ignore`, `collectFonts: false`. The exported session JSON is
sensitive. Screenshot redaction (beyond DOM masking) is a follow-up.
