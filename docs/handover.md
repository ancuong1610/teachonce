# Handover — Cowork session → Claude Code

Everything below is what a fresh Claude Code session needs to pick up the TeachOnce frontend build. Work top to bottom.

---

## 1. State as of handover

**Repo** — `~/development/teachonce`, branch `feature/frontend-ui`, working tree clean, `npm run typecheck` passing.

```
2471f3b docs: record the three-palette conflict found auditing pages 01-06
1416b63 docs: fold page 04 into the toolbar step and drop a phantom ninth state
df34873 docs: add the Figma build brief and point CLAUDE.md at it
9ba3033 feat: add the packages/* frontend monorepo as the working baseline
```

Nothing is pushed. `9ba3033` is the first commit that contains `packages/*` at all — before it the whole monorepo lived only in the working tree.

**Design file** — `wHW7yvfWCqiJ8XblysAjQZ`, pages 00–07. Pages 01–06 audited; 12 fixes applied and re-verified (22/22 assertions pass). Page 00 not audited — it is reference material, not shipped.

**Two documents carry the plan:**

- `CLAUDE.md` — repo conventions, stack, privacy rules, shared contract. Already points at the brief.
- `docs/figma-handoff.md` — the build brief: page map, what already exists, seven steps, locked rules, open decisions.

---

## 2. One-time setup before the first session

### 2.1 Figma MCP — mandatory

The brief addresses everything by node ID. Without a working Figma MCP, Claude Code cannot see the design and will invent it.

**Option A — Figma's own Dev Mode MCP server.** Figma **desktop app** → Preferences → "Enable local MCP server", then point Claude Code at `http://127.0.0.1:3845/mcp`. If that preference is not there, the plan/seat does not include it (this account is a starter tier with a View seat) — use B.

**Option B — `figma-talk`, already installed as an MCP server but not finished.** Two manual steps remain: install the "Cursor Talk To Figma" plugin inside Figma, and run its WebSocket server (`bun socket` in that repo — `bun` is already on PATH).

### 2.2 Plugins still to install

Paste into Claude Code (`/plugin` is interactive; it cannot be run from a script):

```
/plugin install frontend-design@claude-plugins-official
/plugin install typescript-lsp@claude-plugins-official
/plugin install gitlab@claude-plugins-official
```

Do **not** install `playwright@claude-plugins-official` or `context7@claude-plugins-official` — both are already configured as direct MCP servers in `~/.claude.json` and installing them again duplicates the tools.

Restart Claude Code after installing.

### 2.3 Verify before trusting anything

```bash
cd ~/development/teachonce
npm install
npm run typecheck
npm run dev:dashboard     # :5173
```

---

## 3. First session — do not skip the gate

Run `claude` in the repo root and paste:

```
Đọc CLAUDE.md và docs/figma-handoff.md trước khi làm gì.

Trước tiên làm mục 0.2: xác minh Figma MCP chạy được bằng cách đọc node
27:146 trong file wHW7yvfWCqiJ8XblysAjQZ. Nếu không đọc được thì DỪNG
và báo tôi — đừng đoán design.

Nếu đọc được, làm Step 1 (Page 01 Foundations) và chỉ Step 1:
đối chiếu packages/shared/src/tokens.css với page 01 và 36 variable
trong file, rồi báo tôi bảng lệch trước khi sửa bất cứ thứ gì.
Đây là quyết định của team, không phải của bạn.
```

**Why it stops at Step 1.** Three palettes disagree on every semantic colour — the Figma variables, the hardcoded fills in the components, and `tokens.css`. Two dashboard screens already render off the third one. Letting an agent pick a winner and rewrite tokens is the fastest way to break working screens.

Once the palette is decided, subsequent sessions can run a step at a time:

```
Làm Step 2 trong docs/figma-handoff.md. Chỉ Step 2. Commit riêng, typecheck sạch.
```

---

## 4. Decisions that need a human

None of these can be resolved by reading the file — they need the team.

| Decision | Why it matters |
|---|---|
| ~~One source of truth for colour~~ — **SETTLED**, see the statement below the table | — |
| **Warning has no warning colour** | `Status Badge` Tone=Warning (`15:41`) is byte-identical to Neutral and Stopped: same `#eef1f4` pill, same `#6b727a` dot and label. `TeachOnce / Color` ships no amber, so this cannot be fixed by copying a value — someone has to choose one. Directly violates `195:5` "state is never communicated by colour alone": here it is not communicated by colour at all. |
| Text Input Error does not change its border | `16:52` keeps `border/default`; Textarea `17:47` and Select `18:67` both switch to `#d92d36`. Three sibling fields, two behaviours. |
| ~~`#aeb4be` vs `#aeb5bc`~~ — **SETTLED**: typo. `color/border/strong` is `#aeb5bc`; `#aeb4be` has no source anywhere in the file. Normalised in code. | — |
| "Evidence Thumbnail" names two different things | Component set `35:95` is 160×100 with four states; Phase Card contains a plain 64×44 frame with the same name. An implementer will reach for the wrong one. |
| Four text greys, one variable | `text/secondary` `#6b727a` is the only one with a variable. Page 03 also uses `#777f8b` (metadata/helper) and `#5c6470` (footer status), and the toolbar uses `#858c97` for its idle timer. All three are now tokens with no Figma counterpart. Merge them or promote them — not decided here. |
| **Page 04 introduces a violet that exists nowhere else** | Test Step Row Active `75:206` is `#5753d9`: border, indicator fill and the LIVE label. `TeachOnce / Color` has no violet, and no other component on any page uses one. Shipped as drawn, because the design gave the value rather than me inventing one — but it either belongs in the palette or it does not. |
| **Three palette lineages, not one** | Page 03 (recorder) uses `#5c6470` / `#777f8b` / `#f1f2f4` / `#eaf9f1`. Page 04 (Test Lab) uses `#667085` / `#111827` / `#f2f4f7` / `#ecfdf3` — the Untitled UI defaults. Page 05 (Inspector, Setup) uses `#1f2429` / `#6b737d` / `#38404a` / `#4d545e` / `#59616b` / `#526071`. Each is a near-duplicate of the last. Components are shipped at their own frame's values with the near-token named in a comment, rather than silently collapsed. This is the reconciliation the palette statement's deadline refers to. |
| ~~Evidence Thumbnail overlay labels~~ — **FIXED**, see the table below | — |
| **Two status pills** | `Status Badge` `15:47` (page 02, built as StatusPill: neutral/success/recording/warning/stopped) and `Run Status` `44:145` (page 03: Running/Completed/Stopped/Failed/Draft) overlap almost completely, with different tints for the same meanings — Running `#eafbf2`/`#16794d` against Completed `#f1f9f5`/`#27644a`, two greens for two words that mean nearly the same thing. The brief requires Workflow Row to consume Run Status specifically, so both ship. One of them should go. |
| **The screen says the same sentence twice** | On `56:2`, Live Status `63:77` and the Phase Timeline summary `51:170` both read "Running · Step 2 of 4 · Opening invite form", 35px apart. Built as drawn. One of them should go, and the timeline's own footer is the one the component owns. |
| **"Chrome extension" on a page that is not one** | Top Bar `56:3` is named "Chrome Extension Shell" and its pill reads "Chrome extension". The agreed architecture is that the recorder is the extension and the dashboard is a separate web app, so the pill ships reading "Dashboard". If the whole product is meant to live inside the extension, that is a bigger change than a label. |
| **Where does the Evidence Inspector live?** | `133:436` draws it at 1280x720, the size of a dashboard screen. Phase Review `136:423` and `136:537` put the same thing inside the Chrome tab being recorded, where the widest it could be is the viewport minus the 420 side panel. It is built in the dashboard kit. One of the two is wrong. |
| **Review focus tint `136:719`** | The frame dims the recorded page while the review panel is open. That page is the user's own work, mid-task, and the extension would be greying it out. Not built; needs a ruling. |
| ~~Start creating cannot reach Recorder Ready~~ — **FIXED**: the extension's content script already runs on the dashboard origin, so the page asks it over a same-origin `postMessage`. The bridge stores name and goal, switches the overlay on and answers; the toolbar names the session after it. No answer in 1.2 s means no extension, and the modal says so. | — |
| ~~Test Lab fails the release gate~~ — **FIXED**: rebuilt against `76:210` and its seven state frames, which the first pass of step 5 had missed. All eight `195:5` Test Lab boxes now pass. | — |
| **Lock drawn lit at 1/4 in `76:210`** | The Dev Environment frame shows Lock workflow enabled with one of four steps passed. The failure and re-generate frames draw it unavailable, and `195:5` requires it unavailable until every step passes. Shipped per the checklist; the frame should be corrected. |
| **Dashboard ignores the handoff** | Done — Send opens `/library?handoff=<id>` and the bridge posts the session into the page, but no dashboard screen receives it and no Figma frame draws one. The tab opens correctly and shows nothing of the recording. Needs a frame before it is built. |
| **Toolbar moves, against `195:5`** | `195:5` says the toolbar "never wraps and remains top-centered". The product owner chose to let it move: at the top centre it covers the header, menu or search box of many pages — the controls a person is trying to teach. It still starts top-centre, snaps back when dropped within 28px of home, stays inside the viewport, and remembers its place per site in `chrome.storage.local` (`teachonce:toolbar-position`). Grip in the top padding (no Figma geometry changes), drag from the bar background or any disabled control, double-click the grip or press Home to reset, arrow keys nudge 16px (Shift 64). The contract should be updated or the decision reversed. |
| Phase Card has no Hover variant | The row is clickable but has no pre-click affordance. Not invented; the card ships with selection as its only pointer affordance. |
| ~~Reviewing's disabled CTA~~ — **FIXED**: the first real-extension run (`npm run demo:e2e`) stuck here, because Send stayed disabled until every phase was renamed and nothing said so. A phase now counts as checked once its card is opened or it is renamed; the footer reads "Review needed · 1 of 2" with a line saying how Send unlocks. `36:53` and `36:107` both still render. | — |
| The sidebar set has no live-recording frame | `36:237` covers reviewing and sending, but the panel is open while a recording runs and Stop has to be reachable from it. A seventh state was written to match the register of the six. Needs a frame, or a ruling that the overlay toolbar alone owns Stop. |
| Two dark greens | `36:107` and `148:407` mark success with `#147a4b`; page 03's components use `#16794d`. The code ships one green, `--color-success-text` `#16794d`, so the sidebar renders slightly darker than its frame. Same shape as the `#aeb4be` typo but not provably one — needs a human. |
| Re-recording chips | `149:1009` draws the untouched rows with grey chips, though they are reviewed phases and every other frame would draw them green. The code keeps them green and lets the 0.6 dim carry the state. |
| Delete `94:627` on page 04 | A stray remote gloss layer leaves the Phase Cut card double-glossed. Canvas litter, not spec. |
| ~~`Type / Countdown` 96/104 vs 190 px~~ — **SETTLED**: components win, shipped as `clamp(96px, 16vw, 190px)`. | — |

**Colour source of truth.** `tokens.css` is the only runtime source. Values follow the page-03 component fills wherever those define a colour; everything else comes from the `TeachOnce / Color` variables and is marked `[var]` in the file. Page-02 components bind to the variables and therefore disagree with page 03 — for example `--color-action-primary` `#202429` against the `#202328` used by the toolbar and the sidebar. **This must be reconciled before Step 3c/3e**, where page-02 primitives are composed inside page-03 components; two greys one unit apart will sit side by side in the same frame. Nothing is bound to a variable inside Figma itself.

---

## 5. Already done — do not redo

**In code** (inside `9ba3033`):

- `background.ts` — `TEACHONCE_CAPTURE_SHOT` verifies the sender tab is active and its window focused before `captureVisibleTab`. Without this it silently screenshotted whichever tab happened to be visible.
- `Overlay.tsx` — hides `#teachonce-overlay-host` for two frames around each capture; `grabShot()` returns `null` on refusal instead of fabricating a placeholder thumbnail.
- `config.ts` / `content/main.tsx` / `SidePanel.tsx` — `teachonce:enabled` switch, live mount/unmount across tabs, `TEACHONCE_STOP` sent first when switched off mid-recording.

**In Figma** (12 fixes, verified):

| Page | Fix |
|---|---|
| 03 | Stop Hover back to a dark pill `#32363b` + `#d92d36` ring (was solid red, against the locked rule) |
| 03 | Start Hover `#3d4249`, Start Pressed `#0c0e10` + inner shadow — the three were near-identical |
| 03 | Inert lifted from an effective 0.19 to 0.62 / 0.7 |
| 03 | Countdown numeral gradient → solid white; input guard 12 → 15 px |
| 03 | Phase Step Completed now reads as done: `#16794d` fill, white numeral, solid marker |
| 03 | Workflow Row Hover given elevation + `#c8d0dc` border (was byte-identical to Default) |
| 03 | Workflow Row Disabled shows Draft, not a live Running pill |
| 03 | Failed state: "Send failed" in `#b42318`, "Retry sending" fully enabled |
| 03 | Sending state: 4 px progress track added |
| 03 | Re-recording: dimmed rows 0.45 → 0.6, "Finish re-recording" enabled |
| 02 | Icon Button Pressed `#e5e7eb` + inset — was identical to Hover in all three sizes |
| 02 | Text Input Hover border `#aeb5bc` — was identical to Default |
| 06 | `MAKE / Recorder / Start Pressed` wired to the countdown — was a dead end |
| 03 | Evidence Thumbnail overlay labels take the ink, not white. White measures 1.76:1 on the Hover overlay and 1.51:1 on Selected; ink measures 8.95:1 and 10.45:1. The labels were the non-colour half of the 195:5 signal and were invisible. |
| 05 | Evidence Inspector's `‹ 1 / 3 ›` pager and `×` are text nodes in the frame; they ship as buttons with accessible names |

**Audited clean, no action needed:** all 30 screens on page 05 use live instances with zero broken links; the page 06 countdown chain is wired 3 → 2 → 1 → Recording.

**Retracted findings** — reported during review, then disproved. Do not "fix" these, they are correct as they are:

- Recent Run Row copy is not broken — `Message` is a shared component TEXT property, so every variant preview shows one default string by design.
- Workflow Row Stopped does not have a green dot; it is `#98a2b3`.
- Capture Success and Phase Cut Confirmed already share one feedback treatment; "Phase cut" in lower case is past tense, parallel to "Captured".
- The countdown toolbar already renders above the scrim.
- Text Input / Textarea / Select do have focus rings — on the inner `Control` / `Trigger` frame, not the component root.
- Page 04's "Reduced transparency" card is an instance of `State=Inert`, not a ninth state.

---

## 6. Guard rails for the build sessions

- One commit per step; `npm run typecheck` clean before each.
- Branch off `feature/frontend-ui`. **Never push to `main`.** Remote is GitLab; the GitHub URL in `CONTRIBUTING.md` is stale.
- The brief is brownfield — most steps are EXTEND. Never rewrite a working file to match the brief; reconcile and say what changed.
- If Figma and the brief disagree, Figma wins, and say so in the MR.
- Do not start page 05 until every component renders all its states from props and matches its Figma screenshot.

## 7. Rollback

Everything since the baseline is documentation. To get back to the pre-handover code state:

```bash
git reset --hard 9ba3033     # keeps the monorepo, drops the docs commits
```

There is no commit before `9ba3033` that contains `packages/*` — do not reset past it.
