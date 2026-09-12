# TeachOnce Capture v3 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Use test-first red/green evidence for behavioral changes. Do not commit.

**Goal:** Export a reliable `teachonce.capture.v3` evidence packet whose ordered lifecycle, hierarchy, correlations, privacy metadata, and independently replayable rrweb segments can be deterministically validated and previewed by the local backend mock.

**Architecture:** Keep the existing direct MV3 JavaScript design. The pure session module defines the v3 hierarchy and packet contract; the background service worker remains the sole serialized authority for global sequence allocation, lifecycle/state mutation, capture throttling, persistence, export, and submit; the content script owns per-page rrweb recording plus interaction correlation and safe target snapshots. The side panel is a thin controller/review surface, and the Node mock validates references and produces a deterministic non-AI preview.

**Tech Stack:** JavaScript ES modules, Chrome Manifest V3, `@rrweb/record`, esbuild, Node built-in HTTP/test APIs.

**Spec:** Approved `CODEX_APPROVED_HANDOFF` supplied in the task conversation on 2026-09-12; it supersedes `docs/plans/2026-09-12-recorder-spike.md` wherever they conflict.

## Global Constraints

- Export version is exactly `teachonce.capture.v3`.
- Preserve `Session -> Phase -> Attempt -> Segment -> Interaction`; Phase Cut alone creates a business phase, while navigation and tab activation create technical segments in the current phase/attempt.
- Store raw rrweb arrays per independently reconstructable segment and start each new segment with a fresh rrweb recorder/full snapshot.
- Background allocates one authoritative, unique, strictly increasing sequence and records `sessionOffsetMs` plus ISO `occurredAt` for every timeline event.
- Lifecycle includes the approved session, phase, attempt, segment, tab, navigation, interaction, capture, and annotation events as applicable.
- Meaningful interactions use a stable content-generated `interactionId`; pointerdown captures safe accessibility facts and related completion/finalization reuses the ID.
- Never collect or export passwords/credential values. Keep `maskAllInputs: true`; input evidence is redacted/classified metadata only.
- Before/after/manual/state captures retain hierarchy/correlation, request/completion ordering and timing, evidence metadata/reference, review/redaction state, note, and local inline `dataUrl` only for this spike.
- Serialize mutations; enforce `captureVisibleTab <= 2 calls/sec`; deduplicate avoidable captures; verify the active recorded tab; represent capture skips/failures in the timeline.
- On navigation/tab transition, drain and close the old segment, start a fresh segment, emit transition lifecycle, and take a stabilized after-state capture linked to a transition/state correlation ID.
- Annotations support `capture`, `interaction`, and `phase` scopes even though the current UI creates capture notes only.
- Export rejects recording/incomplete sessions and includes privacy and integrity summaries.
- Preserve `<all_urls>` screen-capture permission and the code-level recording host allowlist.
- No AI extractor, n8n compiler/executor, login automation, credential handling, mail send, workbook mutation, full-page capture, screenshot redaction editor, deployment, or non-local submission.
- Use existing dependencies and direct JavaScript; add no dependency unless the required behavior cannot be implemented with current code/platform APIs.
- Do not commit, push, publish, deploy, use destructive Git commands, or modify outside this repository.

---

### Task 1: Pure v3 Session Contract

**Objective:** Replace the legacy pure model with a test-driven v3 domain model that establishes hierarchy, authoritative timeline ordering, correlations, lifecycle closure, annotations, privacy/integrity summaries, and export guards.

**Allowed files:** `src/session.mjs`, `tests/session.test.mjs`, `scripts/typecheck.mjs`.

**Dependencies:** None. Use `crypto.randomUUID`, arrays, and plain objects; no Chrome APIs or new packages.

**Explicit non-goals:** Browser capture, rrweb invocation, UI rendering, HTTP validation.

**Interfaces:** Preserve useful existing exports where practical, but expose enough pure transitions for runtime reuse or parity: session start, phase cut, technical segment start/end, interaction start/end/cancel, capture request/outcome, annotation create/delete, stop, and packet assembly. Timeline event records have `{sequence, sessionOffsetMs, occurredAt, type, ...references}`. Packet shape has top-level `version`, `session`, `phases`, `attempts`, ordered `timeline`, `annotations`, `privacy`, and `integrity`; attempts contain `segments`, interactions, and captures, with each segment carrying a raw `events` array.

- [ ] Write tests that fail under v1 for exact v3 version, unique monotonic sequences, required timestamps, complete hierarchy references, and packet rejection before stop.
- [ ] Write tests that fail unless Phase Cut creates a phase/attempt while technical segment transitions remain in the same phase/attempt.
- [ ] Write tests that fail unless before/after captures share an interaction correlation and password/input metadata remains redacted with no value field.
- [ ] Implement the smallest plain-object model that passes those tests and update the static contract smoke check.
- [ ] Run `node --test tests/session.test.mjs`, `npm run typecheck`, and `npm run lint`.

**Observable acceptance criteria:** The pure tests prove timeline order, hierarchy closure, capture correlation, password privacy, and phase-versus-segment semantics; packet assembly rejects recording or structurally incomplete sessions.

**Stop/escalate:** Stop if the approved hierarchy cannot represent a required correlation without a material schema decision; otherwise choose the smallest explicit field names consistent with the handoff.

---

### Task 2: Content Interaction and Background Capture Lifecycle

**Objective:** Implement real MV3 runtime behavior for v3: content-owned interaction IDs and safe target snapshots, background-owned timeline/sequence/state, independently drained segments, correlated before/after/state captures, and honest capture outcomes under throttling and tab safety.

**Allowed files:** `src/extension/content.js`, `src/extension/background.js`, and narrowly necessary test files under `tests/` for pure/extracted browser-independent helpers. Do not alter UI, server, docs, config, or dependencies.

**Dependencies:** Task 1’s packet names and invariants. Continue using bundled `@rrweb/record` with `maskAllInputs: true` and configured `blockSelector`.

**Explicit non-goals:** Full-page capture, screenshot pixel redaction, semantic extraction, AI/n8n behavior, credentials, external submission.

**Message contract:** Content emits rrweb events and interaction lifecycle messages carrying the active segment context. Pointerdown creates `interactionId` and safe target metadata; click/change/input finalization completes the matching interaction where applicable. Content requests linked `before` and stabilized `after` evidence without sending sensitive values. Background validates sender/context against the active segment, allocates every timeline sequence, and stores capture metadata separately from `evidenceRef`/optional inline payload.

- [ ] Add failing tests for any browser-independent privacy, target-snapshot, correlation, timeline, or capture-policy helpers introduced by the implementation.
- [ ] Update content interaction tracking so target facts are bounded and password/credential values are never included; reuse interaction IDs through completion/cancellation.
- [ ] Update background runtime state to v3 lifecycle records and exact hierarchy, keeping all state mutations on the existing serialized queue.
- [ ] Implement one serialized capture scheduler that enforces at most two actual `captureVisibleTab` calls in any second, deduplicates avoidable identical pending requests, verifies the active recorded tab, and records requested/completed/failed or skipped outcomes instead of swallowing them.
- [ ] Make tab activation/navigation close and drain the previous segment, emit transition lifecycle, start a fresh rrweb segment/full snapshot, then request a stabilized `state`/`after` capture linked to a transition correlation ID.
- [ ] Keep explicit manual capture and local submit behavior, but export only stopped/complete v3 packets with privacy/integrity summaries.
- [ ] Run focused tests, `npm run lint`, `npm run typecheck`, `npm test`, and `npm run build`.

**Observable acceptance criteria:** Built bundles contain `teachonce.capture.v3`, interaction/correlation lifecycle strings, `maskAllInputs`, and capture failure lifecycle; no content message contains entered values; each segment owns its raw rrweb array; navigation/tab activation never creates a phase.

**Stop/escalate:** Stop if Chrome cannot provide the required visible-tab capture or content/service-worker message behavior. Do not use credentials or a personal profile to verify.

---

### Task 3: Review UI, Validator, Fixture, and Documentation

**Objective:** Make live review/counts and the local backend consume the v3 contract accurately, with scoped annotations, strict deterministic validation, and truthful production-storage/privacy documentation.

**Allowed files:** `src/extension/sidepanel.js`, `src/extension/sidepanel.html`, `src/extension/sidepanel.css` only if needed, `src/server.mjs`, `tests/server.test.mjs`, `tests/fixture.json`, `README.md`, `package.json`, `scripts/build.mjs` only for version/lint coverage required by this task.

**Dependencies:** Tasks 1-2 packet shape and stored runtime records.

**Explicit non-goals:** New polished UI, interaction/phase annotation creation controls, AI interpretation, n8n generation, blob service implementation, screenshot-redaction claims.

- [ ] Write failing validator tests for wrong version, duplicate/non-increasing sequences, dangling hierarchy/correlation references, open phases/attempts/segments, missing raw rrweb arrays, and captures with invalid hierarchy/correlation.
- [ ] Implement deterministic v3 validation and a stable preview explicitly labeled non-AI/non-n8n.
- [ ] Replace the fixture with a valid closed v3 packet that exercises timeline, hierarchy, interaction/capture correlation, annotations, privacy, and integrity.
- [ ] Fix side-panel counts by summing `segment.events`, interactions, and captures; require a nonblank goal before Start; display evidence payload through its local reference/inline field; keep capture-note/remove review behavior backed by scoped annotation lifecycle.
- [ ] Update build/package version strings as needed and ensure lint checks sidepanel code.
- [ ] Update README for the native Side Panel flow, automatic linked evidence, Phase Cut versus technical segments, local inline payload versus production blob storage, masking limitations, pending screenshot review/redaction status, local-only submit, and deterministic non-AI/non-n8n preview.
- [ ] Run `node --test tests/server.test.mjs`, `npm run lint`, `npm run typecheck`, `npm test`, and `npm run build`.

**Observable acceptance criteria:** Validator rejects every named invariant failure and accepts the fixture; review reports accurate interaction/event/capture totals; fixture POST returns a deterministic explicitly non-AI/non-n8n preview; documentation makes no unimplemented redaction claim.

**Stop/escalate:** Stop only if runtime packet fields and validator requirements cannot be reconciled without changing the approved contract.

---

### Task 4: Final Integration, Evidence, and Review Repairs

**Objective:** Verify the exact integrated repository and generated extension, then address only evidence-backed correctness or simplicity findings.

**Allowed files:** Files changed by Tasks 1-3; repair only concrete findings. No new architecture or dependencies.

**Dependencies:** Tasks 1-3 complete.

**Explicit non-goals:** Interactive use of personal Gmail/Excel accounts, deployment, commit/push, speculative cleanup.

- [ ] Run `npm run lint`, `npm run typecheck`, `npm test`, and `npm run build` fresh.
- [ ] Start the local API, verify `GET /api/health`, POST `tests/fixture.json`, record status/body, and stop the server.
- [ ] Inspect `dist/extension/manifest.json` for MV3, native Side Panel, configured recording matches, and preserved `<all_urls>` capture permission.
- [ ] Inspect bundle strings for `teachonce.capture.v3`, required lifecycle families, correlation IDs, input masking, and local mock endpoint behavior.
- [ ] Inspect actual changed files/status and commission an independent adversarial correctness/security review.
- [ ] Commission a Ponytail simplicity review; if either review finds actionable defects, dispatch one focused repair, rerun affected checks plus the full acceptance suite, and request fresh review.

**Observable acceptance criteria:** Every acceptance command and local API check passes; generated artifacts reflect v3; independent review has no unresolved critical/important findings; final diff remains direct and dependency-free.

**Stop/escalate:** Stop only for the handoff’s explicit escalation conditions or if focused repair cannot restore passing verification.
