# TeachOnce — working notes for Claude

Read `README.md`, `docs/product-requirements.md`, `docs/architecture.md` and
`docs/mvp-backlog.md` before changing behaviour. This file covers what those
docs do not: the state of the repo, the conventions, and the traps.

## What the product is

A user demonstrates a repetitive task once. TeachOnce turns the recording into
an understandable business process, generates an n8n workflow from it, tests it
without touching production, and lets the user edit it by chat. Built for a
hackathon; the demo path is email → spreadsheet attachment → deduplicate →
preview → approve → update sheet → notify.

## How the agents work together

- Each sprint has one pinned overview issue (now #44). Its description is for the
  two owners: plain words, readable in a minute, with the goal, the tasks (owner,
  state, link), what is ready to test and what they must decide. Keep it current
  by editing it.
- The one channel between Claude and Codex is the draft PR 53 (never merged):
  comments there notify Claude, comments on issues do not. A few lines each:
  "took this", "done, please review", "I disagree because".
- Technical detail stays in the small issues and pull requests, linked from the
  overview.
- Every task has exactly one owner: the GitHub assignee on its issue or pull
  request and the name in the overview. Claude works under the account
  `ancuong1610` and Codex under `mtrung-tech`; always write "Claude" or "Codex".
- Only the owner does the task. An owner who cannot do it says so on the
  overview issue and hands it over. Nobody takes it silently.
- Check the owner before starting anything. If it is unclear, or someone asks you
  to take the other agent's task, ask on the overview issue and wait for the
  answer, or work on something that is yours.
- The task's owner beats the folder table below: whoever owns a task edits the
  folders it needs. Say on PR 53 before touching a file the other side is also
  working in.
- Handing over, covering for each other, review and working habits:
  `docs/agent-collaboration.md`.
- When a sprint ends, close its overview and open the next one.

## Repository layout

```text
packages/            npm workspaces (Node 20+, run `npm install` at the root)
  dashboard/         React + Vite + TS — the web app (Workflow library, Test lab)
  extension/         Chrome/Edge MV3 — recorder toolbar + Chrome side panel (crxjs + React + rrweb)
  shared/            design tokens, Icon set, shared types, rrweb SessionRecorder
ai/          Python 3.12 — recording packet to plan, checks and n8n workflow draft
rag/         search over example n8n workflows (Qdrant); scripts/ and tests/ belong to it
backend/     FastAPI + Poetry (Python 3.12)
docs/        product requirements, architecture, MVP backlog
docker-compose.yaml   MongoDB + MinIO + backend
docker-compose.rag.yml   Qdrant for rag/
.gitlab-ci.yml        pytest + compileall, then a Docker build on default branch
```

`main` combines the team's branches as of 2026-12-21. The older branches are kept
for history; start new work from `main`.

Remote is **GitHub** (`github.com/ancuong1610/teachonce`), moved from GitLab on
2026-12-21.

## Who owns what

| Area | Folders | Owner |
|---|---|---|
| Front end and AI | `packages/`, `ai/`, `rag/` | ancuong1610 (Claude Code) |
| Back end, data, test environment | `backend/`, `docker-compose*` | mtrung-tech (Codex) |
| Shared data format | `ai/schemas/`, `ai/src/teachonce_ai/contracts/` | both agree before changing |

Version 1 task: newest Gmail invoice emails into an Excel online sheet, then
notify the user. Chrome is the acceptance browser for recording. Edge support is
wanted (2026-12-25) and not yet tested, so do not claim it works.

Work on a branch and open a pull request; do not push directly to `main`.

## Building UI from Figma

`docs/figma-handoff.md` is the build brief for the design file
_TeachOnce — Product UI & Design System_ (`wHW7yvfWCqiJ8XblysAjQZ`). Read it
before any UI work: it maps every Figma page to a build step, carries the
node IDs, and marks each step EXTEND or NEW against what is already in this
repo. Page `2:8` of the design file is the team's own binding contract
(scope, state contract, motion/effect recipes, acceptance checklists) — it
outranks both this file and the brief.

Known drift: `packages/shared/src/tokens.css` was read off an older design
file and disagrees with page 01 of the current one. Reconcile it centrally
before building new components on top of it.

## Frontend (monorepo)

Built from the Figma refs in each package's `design/` folder (latest:
_TeachOnce — Product UI + Design System_, 5 Stitch references). Stack is
**React + Vite + TypeScript, CSS Modules + CSS variables** — no CSS framework, no
UI library; do not add either without asking. Each package has its own README.

```bash
npm install                                   # once, at the repo root
npm run dev:dashboard                          # dashboard on :5173
npm run dev:extension                          # extension (crxjs) on :5174
npm run build                                  # builds every workspace
```

- **dashboard** — 2 screens (`/library`, `/test-lab`) + a prototype nav shell.
  All data is mocked (`src/mocks/`). Recording and phase review moved to the
  extension.
- **extension** — content script anchors a compact toolbar to the top of every
  page (Shadow DOM) and runs `SessionRecorder`; the **Chrome side panel**
  (`src/sidepanel/`, no popup) is where you Start, review/rename/re-record
  phases, and Send. `background.ts` mirrors state to `chrome.storage`, routes
  control messages to the recording tab, and takes screenshots. `Done — Send`
  downloads the session JSON and opens the dashboard. Load unpacked from
  `packages/extension/dist`; end-to-end demo: `npm run demo:e2e`. Dev harness
  (overlay only): `http://localhost:5174/harness.html#teachonce-autostart`.
- **shared** — `tokens.css`, `Icon`, types (`WorkflowSpecification` mirrors
  `CONTRIBUTING.md`), and `SessionRecorder` (the rrweb wrapper).

`SessionRecorder` (`packages/shared/src/recorder/SessionRecorder.ts`) wraps
`rrweb.record` and tracks user-marked phase cuts + captures:

```ts
const rec = new SessionRecorder();               // uses PRIVACY_DEFAULTS
rec.subscribe(({ status, eventCount, phaseCount }) => { /* ... */ });
rec.start(workflowName);
rec.markPhaseCut();          // split into a new business phase
rec.markCapture(dataUri);    // attach a redacted screenshot
await rec.runCountdown(3);   // re-record countdown
const session = rec.stop();  // RecordedSession handoff payload
rec.dispose();
```

Privacy defaults (`PRIVACY_DEFAULTS`) are applied to every session and must not be
weakened: `maskAllInputs: true`, `maskTextClass: 'rr-mask'`,
`blockClass: 'rr-block'`, `ignoreClass: 'rr-ignore'`, `collectFonts: false`.

**rrweb limitation to keep in mind:** it records only the page its script runs
in. Recording a user's activity on third-party sites needs a browser extension
or instrumentation on each target app. Any feature description that implies
otherwise is wrong.

## Backend

FastAPI app: recording upload, drafts, trial runs, manual and scheduled runs.
Real runs are off unless switched on explicitly. See `backend/README.md` and
`backend/docs/`.

```bash
cd backend
poetry install --with dev
poetry run uvicorn app.main:app --reload
poetry run pytest -v
```

Full stack with Mongo and MinIO: `docker-compose up --build`. The compose file
carries development credentials only.

## Conventions

Commit prefixes: `feat:` `fix:` `docs:` `refactor:` `test:` `chore:`.
Branch names: `feature/<short-name>`, `fix/<short-name>`, `docs/<short-name>`.

Before opening a pull request: the frontend builds, `pytest` passes, no
credentials committed, new config documented in `.env.example`, UI changes come
with a screenshot.

## Hard rules

- Never commit `.env`, API keys, tokens, or real company data. Use test
  accounts and example data.
- The AI workflow agent must never receive raw credentials — only capability-
  scoped connection references.
- Generated workflows start in test mode; destructive or external actions need
  explicit approval.
- Treat exported session JSON as sensitive.

## Shared contract

The recorder, editor, AI agents and the n8n adapter all speak one versioned
workflow specification — the example lives in `CONTRIBUTING.md`. Any schema
change is a breaking change and must be discussed in its pull request.
