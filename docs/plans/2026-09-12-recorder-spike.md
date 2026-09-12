# TeachOnce Recorder Spike Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` to implement this plan task-by-task. Use test-first red/green evidence for behavioral code. Do not commit.

**Goal:** Build a runnable local Chrome MV3 recorder spike that records genuine rrweb events from a safe seeded demo target, captures visible-tab screenshots manually, creates independent phase attempts, exports an evidence packet, and explicitly submits it to a deterministic local mock API.

**Architecture:** One npm/TypeScript project uses esbuild to bundle the extension and copy static assets. A content script owns each live `@rrweb/record` segment; an MV3 service worker owns commands and durable `chrome.storage.local` session state; the popup is a thin controller/review/export surface. A Node `http` server serves the local two-view demo and validates/answers mock commit requests on the same restricted origin.

**Tech Stack:** TypeScript, Chrome Manifest V3, `rrweb`, esbuild, Node built-in HTTP/test APIs, ESLint.

**Spec:** Approved `CODEX_APPROVED_HANDOFF` in the task conversation, reproduced as binding constraints below.

## Global Constraints

- Exact default safe origin: `http://127.0.0.1:4173`; extension host access is restricted to that origin.
- Runtime recording must call `@rrweb/record`; test fixtures must never be presented as runtime recordings.
- `Phase Cut` must stop the current recorder and invoke a fresh recorder for a new phase attempt, producing a new full-snapshot lifecycle; never timestamp-slice one global stream.
- Manual screenshots use `chrome.tabs.captureVisibleTab` and retain tab/page/attempt metadata. No automatic or full-page capture.
- No network before explicit `Submit`; no OAuth, credentials, cookies/auth export, production sites, telemetry, replay/automation, cloud storage, runtime-fetched code, or real account data.
- Mask password inputs and configured private selectors in rrweb. Screenshots and rrweb still require a future redaction/masking policy, documented in README.
- Do not commit, push, deploy, or modify anything outside this repository.
- Required commands: `npm install`, `npm run lint`, `npm run typecheck`, `npm test`, and `npm run build`.

## File Map

- `package.json`, `package-lock.json`, `tsconfig.json`, `eslint.config.js`, `.gitignore`: root tooling and scripts.
- `config/recorder.json`: single build-time safe-origin/private-selector configuration.
- `scripts/build.mjs`: bundle extension/server as needed, generate the host-restricted MV3 manifest, and copy popup/demo assets.
- `src/shared/model.ts`: packet/session/phase/attempt/capture contracts.
- `src/shared/session.ts`: pure Start, event append, capture bookkeeping, Phase Cut, Stop, and packet assembly transitions.
- `src/server/validation.ts`, `src/server/server.ts`: payload validation, deterministic preview, static demo hosting, health and commit routes.
- `src/demo/index.html`, `src/demo/demo.css`, `src/demo/demo.js`: clearly fictional mail-like and sheet-like views with seeded invoice data.
- `src/extension/content.ts`: rrweb lifecycle and command handling.
- `src/extension/background.ts`: active-tab safety checks, durable state, capture, packet export data, explicit submit.
- `src/extension/popup.html`, `src/extension/popup.css`, `src/extension/popup.ts`: six controls, counts, errors, and mock response display.
- `tests/session.test.ts`, `tests/server.test.ts`: domain lifecycle and API validation/ordering regression checks.
- `tests/fixtures/commit.json`: valid deterministic curl fixture.
- `README.md`: exact setup, build, Chrome loading, reset, manual flow, API checks, limitations, and privacy notes.

---

### Task 1: Session Domain and Mock API

**Objective:** Establish the tested evidence model, lifecycle transitions, deterministic validation/preview, and minimal root tooling.

**Allowed files:** Root npm/TypeScript/ESLint/gitignore files; `src/shared/**`; `src/server/**`; `tests/session.test.ts`; `tests/server.test.ts`; `tests/fixtures/commit.json`.

**Dependencies:** Public npm packages only; use Node built-ins for HTTP and tests. No extension or demo implementation in this task.

**Interfaces:**
- Produce `startSession(now, target)`, `appendEvent(state, event)`, `addCapture(state, capture)`, `phaseCut(state, now)`, `stopSession(state, now)`, and `assemblePacket(state)` from `src/shared/session.ts`.
- `phaseCut` finalizes the current attempt and creates a new phase with attempt index `1` and `fullSnapshotExpected: true`; content integration will separately restart rrweb.
- Produce `validateCommitPayload(value)` and `createMockPreview(packet)` from `src/server/validation.ts`.
- Produce `createServer()` from `src/server/server.ts`; GET `/api/health` returns deterministic mock health JSON and POST `/api/recordings/commit` returns a clearly labelled mock preview or HTTP 400 validation errors.

**Acceptance criteria:** Tests prove Start, ordered event collection, manual capture metadata, independent attempts across Phase Cut, Stop finalization, ordered packet segments/captures, malformed payload rejection, and preview phase-order preservation. No network or browser dependencies exist in pure tests.

**TDD and verification:**
1. Write lifecycle and validation tests before implementations.
2. Run `npm test` and record expected failures caused by missing behavior.
3. Implement only enough model/API code to pass.
4. Run `npm test`, `npm run lint`, and `npm run typecheck`.

**Non-goals:** Chrome APIs, rrweb integration, visual polish, persistence adapters.

**Stop/escalate:** Stop if required packages fetch executable code at runtime or if the approved packet fields cannot support phase ordering/capture attribution.

---

### Task 2: Real MV3 Recorder and Local Demo

**Objective:** Integrate genuine rrweb recording, service-worker persistence/capture/submit, popup controls, safe demo views, and a valid bundled extension.

**Allowed files:** `config/recorder.json`; `scripts/build.mjs`; `src/extension/**`; `src/demo/**`; necessary narrow script/dependency changes in `package.json`, lockfile, and TypeScript/ESLint config.

**Dependencies:** Task 1 interfaces. Bundle `rrweb` locally with esbuild; no runtime CDN/imports.

**Interfaces and command contract:**
- Popup sends `START`, `CAPTURE`, `PHASE_CUT`, `STOP`, `GET_STATE`, `EXPORT_PACKET`, `SUBMIT`, and `RESET` messages to the service worker.
- Service worker sends `START_SEGMENT` and `STOP_SEGMENT` to the content script; content sends each genuine `RRWEB_EVENT` back with the active session/phase/attempt IDs.
- `START_SEGMENT` invokes `record({ emit, maskAllInputs: true, blockSelector: <configured selectors> })`; `STOP_SEGMENT` invokes the returned stop function. A Phase Cut performs stop, state transition, then a fresh start invocation.
- Capture calls `chrome.tabs.captureVisibleTab` only on explicit `CAPTURE`, then records data URL plus tab ID/title/URL/window ID and current phase/attempt IDs.
- State is persisted under one namespaced `chrome.storage.local` key after each transition/event batch; only `SUBMIT` performs `fetch('/api/recordings/commit')` against the configured local origin.
- Build emits `dist/extension/manifest.json`, bundled background/content/popup scripts, popup assets, and no remote executable references.

**Acceptance criteria:** Popup exposes Start, Capture, Phase Cut, Stop, Export, Submit and displays phase/event/capture counts plus submit response. Demo supports a fictional mail search for `invoice`, inspection of newest seeded invoices, switching to a fictional sheet, and filling a `Newest invoices` sheet. Manifest is MV3 with only `storage`, `activeTab`, and local-origin host access (plus any strictly necessary download permission if export cannot use a Blob link).

**Verification:** `npm run lint`; `npm run typecheck`; `npm test`; `npm run build`; inspect `dist/extension/manifest.json` and bundled outputs; search built output for `http://`/`https://` references and confirm only configured local API/target data is present, never remote executable imports.

**Non-goals:** Multi-tab recording, re-record UX, replay, automation, automatic capture, production branding, live services.

**Stop/escalate:** Stop if rrweb cannot bundle into an MV3 content script, browser testing would require a personal Chrome profile/credentials, or any dependency requires runtime remote code.

---

### Task 3: Operator Documentation and End-to-End Evidence

**Objective:** Make the spike reproducible by a backend/AI collaborator using exact local commands and the seeded demo flow.

**Allowed files:** `README.md`; `tests/fixtures/commit.json`; only factual corrections required by verification elsewhere.

**Dependencies:** Tasks 1-2 outputs and commands.

**Acceptance criteria:** README gives exact Node prerequisite, install, lint/typecheck/test/build, local server start, health curl, fixture commit curl, unpacked-extension path, reset procedure, and Chrome manual flow: Start → mail-like search `invoice` → inspect newest invoices → Capture/Phase Cut as desired → sheet-like view → create/fill `Newest invoices` → Capture → Stop → Export → Submit. It labels all semantics mock, explains packet fields, and documents privacy, masking/redaction limits, no-network-before-submit, sample-only data, and automatic capture as future policy.

**Verification:** Run every documented shell command that does not require interactive Chrome; compare README paths/ports with generated artifacts; inspect the fixture response for deterministic labelled phase order and capture metadata.

**Non-goals:** Deployment, screenshots of the UI, production hardening, additional features.

**Stop/escalate:** Stop only if documented commands cannot match actual repository behavior without changing approved scope.

---

### Final Acceptance Gate

1. Run the exact requested verification sequence from a clean dependency install.
2. Start the server and verify GET health and fixture POST with curl.
3. Inspect the actual working-tree diff/status, generated manifest, and extension directory.
4. Commission independent adversarial correctness/security review of the complete change.
5. Commission Ponytail simplicity review; repair only actionable defects without weakening requirements.
6. After any repair, rerun relevant checks and request fresh review before reporting completion.
