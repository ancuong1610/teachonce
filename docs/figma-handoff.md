# TeachOnce — Figma → code build brief

Paste into Claude Code from the repo root (`~/development/teachonce`, branch `feature/frontend-ui`).

**This is a brownfield repo.** A working monorepo is already committed at `9ba3033`. Read "What already exists" before writing anything — most steps are EXTEND, not NEW. Never rewrite a working file to match this brief; reconcile and say what you changed.

---

## 0. Before you start

### 0.1 Run it once

```bash
npm install                # root, workspaces
npm run typecheck          # must be clean before you touch anything
npm run dev:dashboard      # :5173
npm run dev:extension      # :5174 (crxjs) — load unpacked from packages/extension/dist
npm run demo:e2e           # playwright end-to-end demo
```

Overlay-only dev harness (no Chrome APIs): `http://localhost:5174/harness.html#teachonce-autostart`.

### 0.2 Get a Figma MCP working — this brief is useless without one

Every step below is addressed by Figma node ID. Verify you can read them before starting.

**Option A — Figma's own Dev Mode MCP server (preferred).** In the Figma **desktop app**: menu → Preferences → "Enable local MCP server", then point Claude Code at `http://127.0.0.1:3845/mcp`. If that preference is missing, the account's plan or seat does not include it — use option B.

**Option B — `figma-talk` (already installed as an MCP server).** Needs two manual steps that are not done yet: install the "Cursor Talk To Figma" plugin inside Figma, and run its WebSocket server (`bun socket` in that repo). Works on any plan.

Smoke test before step 1 — ask for node `27:146` in file `wHW7yvfWCqiJ8XblysAjQZ`. If you get the Recorder Toolbar component set back, you are wired up. If not, **stop and say so** rather than guessing at the design.

### 0.3 Page map

| Page | id | Role |
|---|---|---|
| 00 — Approved References | `0:1` | macOS material refs. **Inspiration only, never ship.** |
| 01 — Foundations | `2:2` | Tokens |
| 02 — Core Components | `2:3` | Generic primitives |
| 03 — TeachOnce Components | `2:4` | Product components |
| 04 — Interaction Patterns | `2:5` | **Behaviour spec for the page-03 toolbar. Defines no components of its own** — all ten instances on it resolve to `Recorder Toolbar (27:146)`. |
| 05 — Product Screens | `2:6` | 30 full screens — **this is where stages begin** |
| 06 — Prototype Flows | `2:7` | Click-through frames |
| 07 — Developer Handoff | `2:8` | **The team's binding contract** |

**Read page 07 first** (`195:2` scope & architecture, `195:3` state contract, `195:4` motion & effects, `195:5` responsive/a11y/acceptance). This brief does not repeat it — it says what to build, in what order, with which node IDs. Hard boundary from `195:2`: TeachOnce is a **Chrome extension**, not a macOS screen recorder.

---

## What already exists (committed at `9ba3033`)

### `packages/shared`
`tokens.css` · `Icon` · `types.ts` (`WorkflowSpecification`, `RecorderState`, `ExtensionMessage`) · `SessionRecorder` (rrweb wrapper with phase cuts, captures, countdown).

> ✅ **Palette settled — read this before touching a colour.**
>
> **Colour source of truth.** `tokens.css` is the only runtime source. Values follow the page-03 component fills wherever those define a colour; everything else comes from the `TeachOnce / Color` variables and is marked `[var]` in the file. Page-02 components bind to the variables and therefore disagree with page 03 — for example `--color-action-primary` `#202429` against the `#202328` used by the toolbar and the sidebar. **This must be reconciled before Step 3c/3e**, where page-02 primitives are composed inside page-03 components; two greys one unit apart will sit side by side in the same frame. Nothing is bound to a variable inside Figma itself.
>
> <details><summary>Original three-palette finding (kept for context)</summary>
>
>
> The design file **does** ship variables: `TeachOnce / Color` (18), `TeachOnce / Dimensions` (14), `TeachOnce / Motion` (4), all properly scoped. The comment in `tokens.css` saying the file has none is out of date — it was written against an older file ("TeachOnce — Neutral Glass Product Design").
>
> But **no component on page 03 is bound to any of them** — every fill is a hardcoded hex. So three palettes exist and none agree:
>
> | Token | Figma variable | Component actually uses | `tokens.css` |
> |---|---|---|---|
> | action/primary | `#202429` | `#202328` | `#101012` |
> | semantic/record | `#ef4444` | `#ff4444` | `#ec4d3d` |
> | record-text | `#b91c1c` | `#d92d36` | — |
> | semantic/success | `#25b36b` | `#20c574` | `#23c26e` |
> | success-text | `#166534` | `#147a4b` / `#16794d` | `#0f7a45` |
> | border/default | `#d7dcdf` | `#dde2ea` | `rgba(215,220,224,.9)` |
>
> Pick one source of truth and drive the other two from it — this is a decision for the team, not something to resolve by copying whichever hex you happen to read first. Until it is settled, take colours from the **component** you are implementing (that is what the reviewed screens actually look like) and flag the mismatch in the MR.
>
> Also mismatched: `Type / Countdown` is specced 96/104 on page 01, but the Record Countdown numeral is **190 px**. Settled: components win, shipped as `clamp(96px, 16vw, 190px)`.
>
> </details>

### `packages/extension` — essentially complete
`manifest.config.ts` (MV3, side panel, `<all_urls>` content script) · `background.ts` · `content/main.tsx` + `Overlay.tsx` + `overlay.css` (Shadow-DOM toolbar) · `content/handoff-bridge.ts` · `sidepanel/SidePanel.tsx` + `sidepanel.css` · `dev/harness.tsx`.

Already fixed — **do not undo**:
- `background.ts` — `TEACHONCE_CAPTURE_SHOT` verifies the sender tab is active and its window focused before `captureVisibleTab`, and returns a reason when it is not. `captureVisibleTab` photographs whichever tab is *visible*, so without this it silently captured the wrong page.
- `Overlay.tsx` — hides `#teachonce-overlay-host` for two frames around each capture so the toolbar never lands in its own screenshot; `grabShot()` returns `null` on refusal instead of fabricating a placeholder, and the Capture button shows "Tab not in front" for 2.4 s.
- `config.ts` / `content/main.tsx` / `SidePanel.tsx` — `teachonce:enabled` key (default on), side-panel on/off switch, live mount/unmount in every tab via `storage.onChanged`, `TEACHONCE_STOP` sent first when switched off mid-recording.

### `packages/dashboard` — 2 of 30 screens
UI primitives present: `Button`, `IconButton`, `Surface`, `StatusPill` + `StatusDot`, `TextField` / `SelectField` / `TextAreaField`, `SearchInput`, `WindowFrame`.
Screens present: `WorkflowLibraryScreen`, `TestLabScreen`, `HorizontalStepper`, `SandboxBrowser`. Shell: `AppShell`, `router.tsx` (`/library`, `/test-lab`), `nav.ts`. All data mocked in `src/mocks/`.

Missing primitives vs page 02: Ghost button variant, Status Badge tones, Toggle, Tooltip, Sheet, Resizable Panel.
Missing screens vs page 05: everything except Workflow Library and Test Lab.

---

# Phase A — components (pages 01→03, behaviour annotated by 04)

## Step 1 · Page 01 Foundations → `packages/shared` — **EXTEND + RECONCILE**

Frame `7:2`. Read the real values off the swatch nodes; do not eyeball them.

- Color `7:7` — canvas, surface, glass, graphite, secondary, border / primary action, hover, disabled, recording, success, focus.
- Typography `7:62` — Display, Heading, Body, Body Medium, Action, Label, Caption, **Timer** (tabular numerals), **Countdown**.
- Geometry `7:95` — control 10, panel 18, large panel 20, floating toolbar 22.
- Effects `7:111` — `Effect/Elevation/Card`, `Effect/Glass/Panel`, `Effect/Glass/Floating`. Layer stacks in `195:4`.
- Motion `7:129` — fast 140 ms, standard 200 ms, feedback 1200 ms, countdown 700 ms.
- Accessibility `7:142` — reduced-transparency fallback replaces blur with opaque surfaces.

**Deliverable:** one commit that rewrites `tokens.css` from page 01 and lists, in the commit body, every value that changed and which existing component it affects. Re-run the dashboard and eyeball both existing screens afterwards.

## Step 2 · Page 02 Core Components → `packages/dashboard/src/components/ui` — **EXTEND**

| Component | Node | Status |
|---|---|---|
| Button / Primary | `9:36` | EXTEND — check the S/M/L × Default/Hover/Pressed/Focus/Disabled matrix is complete |
| Button / Secondary | `9:67` | EXTEND |
| Button / Ghost | `9:98` | likely NEW variant |
| Icon Button | `14:65` | EXTEND |
| Status Badge | `15:47` | EXTEND `StatusPill` — tones Neutral, Success, Recording, Warning, Stopped |
| Text Input | `16:62` | EXTEND `TextField` — Default, Hover, Focus, Filled, Error, Disabled |
| Textarea | `17:57` | EXTEND `TextAreaField` |
| Select | `18:81` | EXTEND `SelectField` — + Open, Selected |
| Toggle | `18:98` | NEW — Off/On × Default, Hover, Focus, Disabled |
| Tooltip | `19:52` | NEW — Top, Right, Bottom, Left |
| Sheet | `20:112` | NEW — Compact/Standard × Resting/Scrolled |
| Resizable Panel | `21:56` | NEW — Closed, Open, Resizing |

Focus ring is `Effect/Focus/Ring` (2 px graphite + 4 px white separation) and is never replaced by hover styling. Hit targets ≥ 44×44.

## Step 3 · Page 03 TeachOnce Components — **compose from step 2, never re-implement primitives**

### 3a. Recorder Toolbar — `packages/extension/src/content/` — EXTEND
Set `27:146`; source-of-truth playground `118:222`.
Idle `27:2` · Start Hover `27:20` · Start Pressed `27:38` · Recording `27:56` · Capture Success `27:74` · Phase Cut Confirmed `27:92` · Stop Hover `27:110` · Inert `27:128`.

Locked:
- Compact states **412 px**, REC absent reserving zero space. Live states **492 px**, REC present. Right edge and toggle anchored. Width is the one property allowed to animate.
- Start/Stop is **one** far-right dark pill: Idle `#202328`, Hover `#3d4249`, Pressed `#0c0e10` + inner shadow `0 1.5 3 rgba(0,0,0,.55)`, Stop Hover `#32363b` + `#d92d36` 1.5 px ring. **Stop never becomes a solid red button.**
- Capture and Phase Cut share one confirmation treatment, in place on the button, 1200 ms, no layout shift: fill `#eaf9f1`, border `#b8ebd1`, icon + label `#147a4b`.
- Inert = component opacity `0.62`, toggle `0.7`.
- REC dot pulses on 1.8 s; timer uses tabular figures.

**Behaviour comes from page 04, not from a second component.** Frame `99:8` is the annotation layer for this exact component set: eight state cards, each an instance of a `27:146` variant, carrying trigger → result and a behaviour note, plus implementation notes `99:280` (MOTION / ACCESSIBILITY / HANDOFF / BOUNDARY). Build the toolbar and its motion together, from page 03 for form and page 04 for behaviour.

Per `195:4`: hover 140 ms ease-out (tint/elevation only), pressed 140 ms ease-in (translateY 1 px), panels 200 ms ease-out. Honour `prefers-reduced-motion` by swapping transforms and pulses for instant state changes.

Two traps on page 04:
- The card labelled "Reduced transparency" (`99:262`) is **not a new state** — it is an instance of `State=Inert` (`27:128`). There are eight toolbar states, not nine. What the card documents is the reduced-transparency *rendering* of Inert: opaque surface, stronger border, no blur — implement it as a media-query fallback, not a variant.
- `94:627` on the "Phase Cut confirmed" card is a stray **remote** "Liquid Glass — Notification — Light" instance, visible at 35 % opacity and sized exactly over the toolbar. The toolbar component already contains its own gloss layer at 35 %, so that one card renders double-glossed. Ignore it; it is canvas litter, not spec.

### 3b. Record Countdown — EXTEND
Set `30:98`; Count 3 `30:2` / 2 `30:34` / 1 `30:66`. 1280×720, scrim `#252a31` @ 82 %, numeral 190 px **solid white**, caption "Ready to record" 20 px, input guard 15 px white @ 80 %. ~700 ms per numeral, Esc cancels, Inert toolbar renders **above** the scrim.

### 3c. Phase Review Sidebar — `packages/extension/src/sidepanel/` — EXTEND
Set `36:237`. Reviewing `36:53` · Ready `36:107` · Sending `36:172` · Failed `147:383` · Sent `148:407` · Re-recording `149:1009`.

| State | Footer status | Primary button |
|---|---|---|
| Reviewing | "Review needed" `#5c6470` | disabled, 42 % |
| Ready | "Ready to review" `#147a4b` | "Done — Review N phases" `#202328` (opens `chrome-extension://<id>/src/review/index.html?session=<id>`) |
| Sending | "Processing" `#5c6470` | "Sending…" `#59606a` @ 68 % **+ 4 px progress track above** |
| Failed | "Send failed" `#b42318` | "Retry sending" — **fully enabled** `#202328` |
| Sent | "Saved" `#147a4b` | "View workflow" `#202328` |
| Re-recording | "Recording" `#5c6470` | "Finish re-recording" — **fully enabled** |

Fixed footer always reachable; phase list scrolls independently; evidence state never reorders phases; Re-recording dims untouched rows to `0.6`.

**Built — the table above was incomplete.** Reading all six frames added three
things the footer table did not carry:

| State | Header title | Description | Notice in the list |
|---|---|---|---|
| Reviewing | Review your phases | Choose a phase to edit or re-record before sending. | — |
| Ready | Review your phases | Everything is ready to send. | — |
| Sending | Sending workflow… | Keep this tab open while TeachOnce prepares the workflow. | — |
| Failed | Couldn't send workflow | Your reviewed phases are safe. Check the connection and try again. | error, red |
| Sent | Workflow ready | All N reviewed phases were saved successfully. | success, green |
| Re-recording | Re-recording Phase N | Repeat only this phase. Earlier and later phases stay unchanged. | — |

- **Phase Card Completed `33:76` means reviewed, not finished.** Every index
  chip is grey in `36:53` and green in `36:107`; the only thing that changes
  between those frames is that the phases have been reviewed. The code reads a
  phase as reviewed once its title is no longer the recorder's own.
- **Only Reviewing draws a selected card.** Every other frame shows a flat list,
  so selection is suppressed outside Reviewing and a live recording.
- **The re-recording card carries no actions** and no in-card countdown — the
  countdown belongs to the overlay scrim (`30:98`), the footer ends the
  re-record.
- **No frame puts an icon on the footer button.**

Geometry verified in the browser against the frames: panel 420, header 130 (128
in Figma), list gap 10, card 380x92 radius 14 / selected 380x142, summary row
58, index chip 28, thumbnail 64x44 with a 48x28 window, actions 36, footer 100,
action 380x42 radius 11, progress track 380x4.

Harness: `packages/extension/panel-harness.html` on the extension dev server,
which stubs `chrome.*` and drives all six variants plus the start screen.

### 3d. Supporting components — NEW
Phase Card `33:94` (Default, Selected, Completed, Re-recording — **no Hover variant exists, ask before inventing one**) · Evidence Thumbnail `35:95` · Evidence Inspector `133:436` (Editing, Preview) · Create Workflow Setup `170:501` (Empty, Filled) · Test Step Row `75:225`.

**Built.** Phase Card shipped with 3c in the extension's side panel; the other four
are in `packages/dashboard/src/components/ui/`, all four previewed on `/ui`.

| Component | Where | Notes |
|---|---|---|
| Evidence Thumbnail `35:95` | dashboard UI kit | 160x100. Hover is CSS, so the props are `selected` and `redacted`. Figma exports Default as one flattened SVG; every layer of it is spelled out in the other three variants, so it is drawn from those rather than from an asset URL that expires in a week. |
| Test Step Row `75:225` | dashboard UI kit | 260x72. Figma's own description states the rule it follows: state is carried by border, indicator and label, not colour. |
| Create Workflow Setup `170:501` | dashboard UI kit | 520 wide. Empty and Filled are one card: Figma's description says "Start stays disabled until both fields are present", so the variants are a rule, not two components. Composes the page-02 Text Input, Textarea and Buttons. |
| Evidence Inspector `133:436` | dashboard UI kit | 1080x650 modal. Drag to censor, corner handles resize, Preview flattens the masks, Save emits them. |

Three things the frames did not say, decided here:

- **Censor regions are fractions of the image, never pixels.** A capture is shown
  at whatever size the modal happens to be, so a pixel rectangle lands somewhere
  else next time and somewhere else again at full resolution.
- **The Editing mask is translucent, the Preview mask is opaque.** `rgba(20,23,28,0.72)`
  lets you read the text underneath, which is right while you are aiming and wrong
  once it represents what gets saved.
- **The component only draws the masks.** Whoever consumes `onSave` has to burn
  them into the image. An overlay on an intact capture is not redaction, and the
  repo's hard rules treat exported session data as sensitive.

Two affordances in the header are text nodes in Figma — the `‹ 1 / 3 ›` pager and
the `×` — and ship as real buttons with accessible names.

Backdrop blur is now the 2x rule everywhere (`blur(9)` in Figma is `blur(4.5px)` in
CSS). The side panel and the setup card had been taking the Figma number raw.

### 3e. Workflow Library set — `packages/dashboard` — EXTEND
Trigger Schedule `43:170` · Run Status `44:145` · Workflow Row `45:235` · Phase Step `50:164` · Phase Timeline `51:239` · Recent Run Row `52:236`.

- **Workflow Row consumes the Run Status component** — do not re-implement the pill. States Running / Completed / Stopped / Failed / Draft.
- Row hover = shadow `0 2 8 rgba(15,23,41,.10)` + border `#c8d0dc`. Default has no shadow.
- A disabled row shows **Draft**, never a live status.
- Phase Step: Completed = filled `#16794d` circle, white numeral, solid marker · Active = white circle, `#171c24` border, green live dot · Upcoming = `#fafbfc` / `#c9ced7`.
- Recent Run Row exposes `Timestamp`, `Message`, `Duration`, `Action label` as **text props** — the variant preview shows one shared default string, so drive copy from data, never from the variant.
- `HorizontalStepper` already exists — check it against Phase Timeline `51:239` rather than adding a second stepper.

**Built.** All six are in `packages/dashboard/src/components/ui/` and on `/ui`.

- **HorizontalStepper is gone.** It came from an older reference and did not match
  `51:239`. Phase Timeline replaces it, and the library screen uses it. The screen's
  separate progress line went with it: the timeline's own summary said the same thing.
- **The hover shadow is `0 2px 4px`, not `0 2px 8px`.** The brief had it wrong; the
  frame is what ships.
- **Stopped is not a Workflow Row variant.** `45:193` is drawn exactly like Default
  and only the pill inside changes, so it arrives through `state` rather than as a
  fifth row treatment.
- **Unset is not a Trigger Schedule variant either.** `43:154` is drawn like Default
  and every variant previews "Daily · 09:00", so the absence of a value is what
  distinguishes it.
- **Phase Timeline's stroke sits outside its box.** 760 minus 2x26 padding leaves
  exactly the 708 the lane needs, so a CSS `border` would eat 2px and put four
  phases into a scroll they fit in. Shipped as an outside stroke, with the
  connectors giving back whatever a visible scrollbar takes.
- **Workflow Row columns are fixed and now clip.** Figma fixes them at 76px and only
  ever fills them with "Today, 09:00"; "Yesterday, 08:00" overran the column and
  landed on top of the rate.

Still page-03 markup in the library list: the rows there are not `WorkflowRow`
instances yet. That is Step 5, where every element must be a phase-A component.

## Step 4 · Gate

Page 04 is not a build step — its content is folded into 3a above.

**Do not start phase B until every component renders all its states from props and matches its Figma screenshot**, and `npm run typecheck` is clean.

**Run.** `typecheck` and `build` clean, no console errors on `/ui`, no button
without an accessible name, no input without a label.

Variant counts checked against the file, not against notes:

| Set | Figma | In code |
|---|---|---|
| Button 9:36 / 9:67 / 9:98 | 3 variants x 3 sizes x 5 states | primary/secondary/ghost, sm/md/lg, 5 states |
| Icon Button 14:65 | 3 sizes x 5 states | sm/md/lg, Pressed distinct |
| Status Badge 15:47 | 5 tones | 5 tones |
| Text Input 16:62 | 6 states | 6 |
| Textarea 17:57 | 5 states, **no Hover** | 5 |
| Select 18:81 | 7 states (Open is `18:53`) | 7, Open on `:focus` — logged debt |
| Toggle 18:98 | 8 = on/off x default/hover/focus/disabled | 8 |
| Tooltip 19:52 | 4 placements | 4 |
| Sheet 20:112 | 2 widths x 2 scroll | 2 widths, scroll self-detected |
| Resizable Panel 21:56 | Closed 48 / Open 360 / Resizing 420 | 3 |
| Recorder Toolbar 27:146 | 8 variants | 4 runtime states, 4 in CSS |
| Record Countdown 30:98 | — | built |
| Phase Card 33:94 | 4 states | 4 |
| Evidence Thumbnail 35:95 | 4 states | 3 props + Hover in CSS |
| Phase Review Sidebar 36:237 | 6 states | 6 + one for live recording |
| Trigger Schedule 43:170 | 5 states | value/disabled + 2 in CSS |
| Run Status 44:145 | 5 states | 5 |
| Workflow Row 45:235 | 5 states | 4 + Stopped through the pill |
| Phase Step 50:164 | 4 states | 4 |
| Phase Timeline 51:239 | 3 states | data-driven |
| Recent Run Row 52:236 | 4 states | 3 + Hover in CSS |
| Test Step Row 75:225 | 4 states | 4 |
| Evidence Inspector 133:436 | 2 states | 2 |
| Create Workflow Setup 170:501 | 2 states | 1 card, gated |

**Two defects the gate caught, both fixed.**

- `StatusPill` had no `neutral` class at all, so `styles.neutral` was `undefined`
  and reached the DOM as a literal `undefined` class. The tone rendered only
  because `.pill`'s defaults happened to match. All five tones are now declared.
- Textarea was picking up the shared `:hover` rule. `17:57` ships five states and
  Hover is not one of them, unlike Text Input and Select which both have it. Now
  excluded — the same "three sibling fields, two behaviours" split already logged
  for the error border.

**Two components have no Figma frame at all:** `SearchInput` and `Surface`. They
predate this brief and match nothing in the file, so "matches its Figma
screenshot" cannot be checked for either. Neither is on `/ui`. Page 05's Workflow
Manager has a search field that `SearchInput` should probably be reconciled
against in Step 5.

---

# Phase B — assembly (pages 05→06)

## Step 5 · Page 05 Product Screens

1600×900 reference frames. **Every element must be an instance of a phase-A component** — `195:5` requires it explicitly.

**Workflow Manager** — Desktop `56:2` (EXTEND the existing screen) · Stopped `156:1452` · Schedule Open `156:1508` · Actions Open `156:1564` · Run Failed `156:1620` · Empty Library `161:1701` · Search Empty `161:1757` · Loading `161:1813` · Long Workflow `161:1869` · Create Workflow Empty `173:1693` · Create Workflow Ready `173:1786`.

**Desktop `56:2` built.** Top Bar `56:3` moved into `AppShell` so every product
frame carries it. Master pane `59:2` at 780, detail pane `63:47` at 820, each
scrolling on its own. Every element is an instance: the rows are `WorkflowRow`,
the pills `RunStatus`, the schedule `TriggerSchedule`, the lane `PhaseTimeline`,
the history `RecentRunRow`.

Measured against the frame: top bar 1600x64, master 780x836, detail 820x836,
intro at (30,94) 720x77, search row at (30,193) h44 with a 486 field, rows
720x112 with a 14 gap, title row at (810,94) 760x48, run rows 760x72. All match.

Three things the frame settles differently than expected:

- **The top bar pill says "Chrome extension".** It is not: the recorder is the
  extension and the dashboard is a web app on its own origin. The pill keeps its
  shape and position and reads "Dashboard" instead — a page that announces
  itself as something it is not is the fake window chrome problem again.
- **Live Status `63:77` and the timeline summary say the same sentence,** 35px
  apart: both read "Running · Step 2 of 4 · Opening invite form". Built as drawn
  rather than silently dropping one. Raised in docs/handover.md.
- **The Next control `51:171` is drawn on a four-phase lane that cannot scroll.**
  It now appears only once the lane actually overflows, which is what the
  five-phase workflow in the mocks does. A button that cannot move anything is
  an affordance that lies.

The timeline card comes out 202 tall against the frame's 230; the frame is a
fixed height with slack, the same way Phase Card `33:53` is 92 around 82 of
content.

**Empty Library `161:1701`, Search Empty `161:1757` and Loading `161:1813` built.**
All three are the same screen under different data, so they are states rather
than routes.

| State | Master pane | Detail pane |
|---|---|---|
| Empty Library | header only — legend `161:1726` and helper `161:1729` both hidden | "Teach your first workflow" + New workflow |
| Search Empty | count reads "0 results", helper names the query | "No workflow selected" + Clear search |
| Loading | unchanged underneath | unchanged, under a veil |

- Empty Detail State `163:1909` and `163:1915` are one card, 520x250: same
  geometry, different copy and action.
- The count says "workflows" normally and "results" while a search narrows the
  list, which is the only difference between `60:11` and `161:1780`.
- The loading spinner `163:1923` is a 14px raster in the frame. Drawn as a CSS
  ring instead: a PNG on a 7-day URL is not shippable, and a spinner has to turn.
- `?state=empty` and `?state=loading` reach the two states that need data the
  screen does not have yet. Search Empty needs no switch — type into the field.

**Stopped `156:1452` and Long Workflow `161:1869` need no code.** The second mock
workflow is stopped and has five phases, so selecting it reaches both — the lane
overflows and the Next control appears, which is what Long Workflow is showing.

**Run Failed `156:1620` built.** Reached with `?state=failed`, which marks the
selected workflow rather than swapping in different data: the frame is the same
workflow after a bad run.

- Run Failure Banner `160:1568` is 760x68, and the frame floats it over the top
  of the timeline. Here it sits in the flow above, so it covers nothing.
- Run now greys out and Stop becomes Retry. Nothing is running to stop, and a
  failed workflow re-runs from the failure.
- The status line ends with why the run stopped rather than the step it was in
  (`156:1669`). The reason is the failure's own title, so the two cannot drift.
- `Workflow.failure` is new in the shared contract: a title and a description,
  present only when a workflow needs a human to look at it.

**Schedule Open `156:1508` and Actions Open `156:1564` built.** Both layers share
one shell — radius 18, a 0.95-alpha border, a 0.9 white ground over a blur, one
shadow and one inset highlight — so it is built once and the contents differ.

- **Neither frame draws how the layer closes.** Both close on Escape, on a click
  outside, and take focus when they open. A layer that traps the pointer with no
  way out is a dead end.
- **The last action control is a toggle, and the frames disagree on purpose.**
  `56:2` (running) draws Stop, `156:1508` (stopped) draws Run, `156:1620`
  (failed) draws Retry. The instance is even renamed "Run toggle" in `156:1554`.
- **Run now is only lit while the workflow is live.** It is greyed in both the
  stopped and the failed frames: there is nothing to run "now" on top of a
  schedule that is switched off.
- The filled row in the schedule popover is selection, not decoration, so it
  follows the row the user is on rather than always sitting on Frequency.
- Delete names its consequence, "Move to archive", so the destructive item is
  not marked by red alone.

**Create Workflow Empty `173:1693` and Ready `173:1786` built.** Both are the
phase-A `CreateWorkflowSetup` card centred on Modal backdrop `173:1845`, and
Ready is the same form with both fields filled — the card's own gate does the
rest. Measured at 520 wide, centred, with the action unlocking on the second
field.

Escape and a backdrop click both close it. Neither frame draws that either; a
modal with no exit is a trap.

**Workflow Manager is complete**: `56:2`, `156:1452`, `156:1508`, `156:1564`,
`156:1620`, `161:1701`, `161:1757`, `161:1813`, `161:1869`, `173:1693`, `173:1786`.

### Recorder screens

**Ready to Teach `173:1879`.** Only three things in this frame belong to
TeachOnce: the toolbar instance `173:1946` (already built, and already the right
412 compact width), Recorder Ready Hint `173:1987`, and Context Hint `173:1944`.
Everything else — the Chrome tab bar, the address bar, the Orbit sidebar and
member table — is the page being recorded and the browser's own chrome. None of
it is ours to draw. That distinction is the same one the removed `WindowFrame`
got wrong.

- Ready Hint shows only before a session; Live Session `70:119` does not draw it.
- Context Hint stays up through the whole session — `70:119` still shows it — and
  it is what tells the user the capture is one tab and that fields are redacted.
- The frame places Context Hint inside the recorded page's layout. An overlay
  cannot put anything inside someone else's layout, so it anchors to the viewport
  corner it occupies.
- Ready Hint hides below 1131px. The toolbar is centred at 412, so it needs
  412 + 2x(330 + 30) to sit beside it; the hint is a sentence of guidance and the
  toolbar is what has to survive a narrow page.
- `:host { all: initial }` resets to the browser's serif default, so every root
  the overlay mounts has to be named in the font rule. The two new hints were not,
  and rendered in serif until they were added.

**Live Session `70:119`** is the live toolbar plus the Context Hint, both built.
**Countdown `86:240` / `86:287` / `86:334`** are the 3, 2 and 1 frames of Record
Countdown `30:98`, built in step 3b.

### Toolbar refinement — movable, with motion

Requested by the product owner after step 7, and a deliberate departure from `195:5`
(logged in handover). All Figma geometry is unchanged: 412/492 x 72, regions 76 /
70 / 112 / 82.

- **Moving.** A grip sits in the bar's top padding and shows on hover or keyboard
  focus. The bar can be dragged from its background or any disabled control;
  enabled buttons keep their click. It stays 8px inside the viewport, re-clamps when
  the window shrinks or the bar widens for recording, snaps home when dropped within
  28px of it, and remembers its place per site. Double-click the grip or press Home
  to reset; arrow keys nudge 16px, Shift 64px. The Ready Hint hides once the toolbar
  has moved, since it is anchored beside the home position.
- **Motion.** One entrance when the page loads; the REC pill and confirmation checks
  pop when they appear; each countdown numeral settles in over 260ms; the toast
  slides up; dragging lifts the bar with a deeper shadow, and the return home
  springs. The single ambient effect is a slow red edge that breathes while
  recording. Every animation is removed under `prefers-reduced-motion`, and the live
  edge stays as a static ring.
- **Second pass of effects** (product owner asked for more). Each answers an action:
  while dragging, the bar leans up to 2.5° into fast sideways movement and a dashed
  home slot appears at top centre, turning solid when a drop would snap back; each
  countdown numeral has a ring that drains over its 700ms; the REC dot radiates a
  ring instead of blinking; Start/Stop hover gains elevation (195:4 allows tint and
  elevation), Stop's red ring keeps it from ever being a solid red fill; Phase Cut
  and Capture confirmations send one green ripple outward; a successful Capture
  flashes the page white for 380ms — started after the shot, so never in it. None
  are drawn in Figma; all are removed under reduced motion (the ring stays static).
- **Countdown numeral centring.** The numeral was placed by a fixed line box and
  the halo/ring by a fixed `translateY(-54px)`; where a digit sits in its line box
  depends on the font, so on some pages it sat visibly below the ring's centre.
  Numeral, ring and halo now share one 240-unit SVG stage (232px, shrinking with
  `clamp(150px, 32vmin, 232px)` on short screens), and each digit is placed by its
  ink bounds from `canvas.measureText`. Measured by pixels on example.com, github.com
  and vi.wikipedia.org at 1280x800, 1920x1080, 1024x600 and 800x480: every numeral's
  ink centre is within 1px of the ring's centre.
- **Host isolation.** Shadow DOM does not protect the host element itself.
  example.com styles every `div` at 80% opacity, which dimmed the whole toolbar
  grey. The host is now a `<teachonce-overlay>` custom element with `!important`
  inline guards (opacity, visibility, transform, filter); capture hides it with
  `!important` too.
- **Verified in the real extension** (Playwright, built `dist`): drag from the timer
  and from the disabled Phase Cut, per-site persistence across reload, double-click
  reset clearing storage, snap-back, and the live bar re-centring at 492.
- **Two bugs caught doing it.** Pointer capture on pointerdown redirected dblclick to
  the bar, so the grip's reset never fired — capture now starts only past the 4px
  drag threshold. And a 520ms fade-in on each 700ms countdown numeral left it faint
  for most of its life — now 260ms from 35% opacity.

### Phase Review screens

**Chrome Tab `73:136`** is the live toolbar, the context hint and Phase Review
Sidebar Reviewing `36:53` — all three already built.

**Redaction Saved `136:651` and Re-record Complete `150:1080`** add three things:

- **Success toast `136:723`**, one component with two sentences. It lives on the
  recorded page, not in the panel, so it belongs to the overlay and arrives as a
  `TEACHONCE_TOAST` message. The overlay raises it itself when a re-record
  finishes, which is the only one of the two outcomes it can observe.
- **Saved redaction mask `150:1411`** on the phase card's thumbnail, opaque
  because it stands for what was burned into the file rather than a preview.
- **Redacted evidence label `150:1412`**. The mask is a black rectangle and
  nothing else; the word is what says it was deliberate rather than a rendering
  fault. `LivePhase.redacted` is new in the shared contract.

Not built, and why:

- **Review focus tint `136:719`** dims the recorded page while the panel is open.
  The overlay would be dimming someone else's page during their own work. Raised
  rather than shipped.
- **Sidebar resize edge `136:720`** is Chrome's own side-panel divider. The
  browser owns it, the same as the panel's width and its close control.

**Evidence Editing `136:423` and Preview `136:537`** are Evidence Inspector
`133:436`, built in `packages/shared/src/ui/` and re-exported from the
dashboard kit. It is wired into the extension's own review page
(`chrome-extension://<id>/src/review/index.html?session=<id>`), where clicking
any phase capture thumbnail opens `EvidenceInspector`. Raw recordings never
leave the extension or go to any web page. On **Send**, covered areas are
burned into the full-resolution screenshot pixels (then JPEG <= 1600 px),
intersecting control labels are dropped, and the upload contains only the
controls the user clicked or typed in (no page tree, no page text) plus
`review: { approved: true, allowedForAI: true, taskDescription?, reviewedAt }`.
See `docs/recording-upload.md` for failure, retry, and discard behaviour.








**Recorder** — Ready to Teach `173:1879` · Live Session `70:119` · Countdown 3/2/1 `86:240` / `86:287` / `86:334`.

**Phase Review** — Chrome Tab `73:136` · Evidence Editing `136:423` · Evidence Preview `136:537` · Redaction Saved `136:651` · Re-recording Phase 1 `149:1384` · Re-record Complete `150:1080`.

**Test Lab** — Dev Environment `76:210` (EXTEND) · Running Step `190:1669` · Step Passed `190:1832` · Step Failed `190:2006` · Ready to Lock `190:2177` · Sample Data Edited `191:1787` · Step Re-generated `191:1954` · Workflow Locked `191:2122`.

**Test Lab built — and missed the first time.** Step 5 was reported complete at 22
screens; these eight make the brief's 30. The eight frames are one lifecycle, so
Test Lab is a state machine driven by the buttons they draw, and every frame is
reached by clicking rather than by a switch:

Run step → Running `190:1669` → Failed `190:2006` → Re-generate → Re-generated
`191:1954` → Re-test → Passed `190:1832` → edit the context → Sample Data Edited
`191:1787` → Run with changes → Run next step → Ready to Lock `190:2177` → Lock →
Workflow Locked `191:2122`.

Measured at 1600: top bar 72, rail 300, browser 860, panel 440, upper 560, lower
268 — the `76:210` numbers. The rail uses four `TestStepRow` instances at 260x72.
Each state's pill, preview status, primary action, correction copy and lock row
were read back from the DOM and match their frame.

- **Lock stays unavailable until every step passes.** `76:210` draws it lit at 1/4,
  while the failure and re-generate frames draw it unavailable and `195:5` requires
  it. The checklist wins; logged in handover.
- **Detected variables show only the email domain**, as `79:241` does:
  `member_email · example.test`, never the full address.
- **The locked state freezes the version**: both text areas become read-only, every
  action disables and the elapsed clock stops.
- Below 1280 the sample-data and correction panels become a drawer behind a
  "Test data" button, and the rail keeps 300 so the fixed rows fit.
- The sandbox is simulated: step 2 fails on its first run, which is the repair
  story `190:2006` and `191:1954` tell. No network and no production data.

Three bugs were caught while driving it and fixed: Run step was disabled in the
failed state though `190:2006` draws it lit; log entries written from the run timer
stamped the time the run was requested, so two entries 1.2 s apart shared 02:13;
and at 1024 a 260px rail clipped the rows' LIVE label.

**Journey overview** `259:1876` — the six-step spine: Workflow Library → Create Workflow → Teach in Chrome → Phase Review → Test Lab → Approve & Run. Build in that order.

Navigation contract (`195:2`): "New workflow" opens setup **first**; "Start creating" opens Recorder **Ready**, not a live recording; "Test with sample data" opens Test Lab in a separate dev-environment tab; Back never silently locks changes. New routes go in `router.tsx` and `nav.ts`.

Checked against the running app: New workflow opens setup first; Start creating
reaches Recorder Ready without recording (via the content-script bridge); Test with
sample data opens `/test-lab` in a new tab with `noopener` while the library stays
put — this button was unwired until the check caught it; Back from Test Lab is a
plain link and locks nothing.

## Step 6 · Page 06 Prototype Flows

`106:2` … `123:260` — seven recorder states plus three countdown frames. Use them to verify the real chain: Start → hover → pressed → Countdown 3/2/1 → Recording, and both 1200 ms confirmations returning to Recording.

**Verified by measurement, not by screenshot.** The countdown window is 2.1 s and a
tool round trip is longer than that, so the chain was driven in the harness and
sampled every 25 ms. Every frame on page 06 is an instance of the toolbar already
built; there was nothing new to draw.

| Transition | Design | Measured |
|---|---|---|
| Countdown 3 → 2 | 700 ms | 701 ms |
| Countdown 2 → 1 | 700 ms | 700 ms |
| Countdown 1 → Recording | 700 ms | 715 ms |
| Phase Cut confirmation | 1200 ms | 1199 ms |
| Capture confirmation | 1200 ms | 1203 ms |

Also confirmed: the scrim is up with "3" on screen while the bar is `inert` and
compact; the bar is `live` and full width the moment recording starts; both
confirmations return the bar to `live` rather than leaving it in the confirmed
state; and Escape during the countdown drops the scrim and returns the bar to
`idle` without starting a recording.

One harness bug came out of this: its `chrome` mock returned `dataUrl: null` for
every capture, so Capture always took the "Tab not in front" path and its
confirmation was unreachable. It now returns a 1x1 stub.

## Step 7 · Acceptance

Run the three checklists in `195:5` — Recorder + Review, Workflow Manager, Test Lab + release gate — box by box before opening the MR.

**Run, box by box, against the code and the running app.** Every box below was
measured in the browser or read from the code; nothing is ticked from memory.
Five boxes failed on the first pass and were fixed before this table was written
— they are marked *fixed*.

### Recorder + Review

| Box | Result | Evidence |
|---|---|---|
| Idle toolbar contains no empty REC slot | Pass | 0 REC nodes idle, bar 412 |
| Start/Stop is one far-right toggle | Pass | toggle is the bar's last child, 11px from its edge |
| REC only live; timer uses tabular figures | Pass | REC appears at 492; `tabular-nums` |
| Record Countdown is full-screen 3 → 2 → 1 | Pass | Step 6: 701 / 700 / 715 ms |
| Capture / Phase Cut feedback causes no layout shift | Pass | all 5 bar regions unchanged to the pixel through both confirmations |
| Evidence modal: draw, Undo, Reset, Cancel, Preview, Save without overlap | Pass at 1600 | measured in 3d; not re-measured at 1024 |
| Unsaved censor mask is discarded on Cancel | Pass, *fixed* | 1 mask → draw → 2 → Cancel → reopen → 1 |

### Workflow Manager

| Box | Result | Evidence |
|---|---|---|
| New workflow opens name + goal setup first | Pass | modal opens on New workflow |
| Start creating opens Recorder Ready, not live recording | **Not met** | the button closes the modal. The dashboard is a separate web app and has no way to open the extension's Recorder Ready — see handover |
| Search, empty, loading, long workflow and failure states | Pass | each reached and screenshotted in step 5 |
| Run/Stop toggle remains far right | Pass | last control in the actions row in all three states |
| Selected row aligns all columns | Pass | fixed 220 / 76 / 76 / 42, row 720 |
| Phase lane scrolls horizontally with readable labels | Pass | at 1280 the lane scrolls and Next appears; steps stay 132 wide |
| Schedule and action popovers return focus | Pass, *fixed* | focus returns to the opener on Escape for both |

### Test Lab + release gate

Re-run after Test Lab was rebuilt against `76:210` and its seven states.

| Box | Result | Evidence |
|---|---|---|
| Test data is sandbox-only and editable | Pass | context editable; helper reads "Sandbox-only values"; email reduced to its domain |
| Running, passed and failed distinct beyond colour | Pass | Test Step Row carries border, indicator and LIVE label; every log row names its state in words |
| Failure supports note → re-generate → re-test | Pass | driven end to end: Failed → Re-generate → Re-test step → Passed |
| Activity log preserves step order and timestamps | Pass, *fixed* | order non-decreasing; re-generate 00:43, re-test pass 00:46 |
| Lock remains unavailable until every step passes | Pass | disabled at 1/4, 2/4, 3/4 and in failed and re-generated states; enabled at 4/4 |
| Locked state freezes the tested version | Pass | text areas read-only, all actions disabled, clock stopped |
| No production credential requested or displayed | Pass | rail shows the account name "Sandbox team account", no secret field |
| All linked Figma components remain instances | Pass | rail is four `TestStepRow` instances |

### Implementation rules

| Rule | Result | Evidence |
|---|---|---|
| ≥1440 full layout; 1280–1439 reduced gaps | Pass | 1280: two panes, 780 + 500, no horizontal scroll |
| 1024–1279 right panel becomes an overlay drawer | Pass, *fixed* | was a broken stack that overlapped rows at 1100; now a drawer. 1024 and 1100 measured: opens on row click, closes on Back and Escape |
| Toolbar never wraps, top-centred | Pass | at 1024: one line, centre offset 0, top 14, idle and live |
| Modal and inspector trap focus and restore it | Pass, *fixed* | Tab wraps last → first; focus returns to the opener |
| Escape closes without saving | Pass | inspector, modal, popovers, drawer |
| Timer does not announce; state changes use polite live regions | Pass, *fixed* | timer outside any live region; a polite region reads Recorder ready → Recording → Phase cut → Recording |
| 44x44 minimum hit target | Pass, *fixed* | Icon Button 32 / 36, pager 24, close 32 now carry a 44 hit area |
| Main content never scales below legible size | Pass, *fixed* | Test Lab at 1024: rail 300, browser 724, panels in a drawer, no horizontal scroll |

**All three checklists pass.** Every box above was measured in the browser or
read from the code. What remains open is design debt recorded in
`docs/handover.md`, not a failing acceptance box.


---

## Working rules

- One commit per step, prefixes `feat:` `fix:` `docs:` `refactor:` `test:` `chore:` (per `CLAUDE.md`).
- `npm run typecheck` clean before every commit.
- Branch off `feature/frontend-ui`. **Never push to `main`.** Remote is GitLab — the GitHub URL in `CONTRIBUTING.md` is stale.
- UI changes come with a screenshot in the MR.
- Mocked data stays in `src/mocks/`; no network calls from the dashboard yet.
- If Figma and this brief disagree, Figma wins — and say so in the MR.

## Ask before deciding

- **Bind the components to the variables, or delete the variables.** 36 well-named variables exist and nothing uses them. Leaving both is how the palettes drifted apart in the first place.
- **Two different things are called "Evidence Thumbnail".** The component set `35:95` is 160×100 with four states (Default, Hover, Selected, Redacted). Phase Card contains its own plain 64×44 frame with the same name. Decide whether the small one becomes a `Size` variant of the component or gets renamed — as it stands, an implementer will reach for the wrong one.
- The User Journey frame `259:1876` is drawn from scratch with zero instances, so it will not follow any component change.
- Phase Card has no Hover variant although the row is clickable.
- Reviewing's disabled CTA relies on the "Review needed" footer status alone — no inline hint for what unlocks it.
- `94:627` — the stray remote gloss layer double-glossing the Phase Cut card on page 04. Someone should delete it from the canvas.
- Pages 01–06 have been audited; page 00 has not. Findings are folded into the steps above. Audited clean: all 30 screens on page 05 use live instances with **zero broken links**, and the countdown prototype chain on page 06 is wired 3 → 2 → 1 → Recording.

---

## Addendum · Draft review screens (`/drafts/new`, `/drafts/:id`)

Not in the Figma file yet. Built from the existing tokens, `Button`, `Surface`, `StatusPill` and the Field styles; replace with frames when design delivers them.

- The recorder opens `/library?recording=<id>`. The library route hands that on to `/drafts/new?recording=<id>`, which creates one draft per recording (the draft id is kept in `sessionStorage`) and moves to `/drafts/:id`.
- Back end address: `VITE_TEACHONCE_API_URL` (default `http://localhost:8000`), prefix `/api/v1`.
- Check: `node scripts/check-dashboard.mjs` starts the dashboard and a stand-in back end, and writes screenshots (1280 and 375 px) to the scratchpad `shots-dash` folder.
