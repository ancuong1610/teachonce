# TeachOnce Recorder Spike

An isolated Chrome recorder that exports a correlated `teachonce.capture.v3` evidence packet. It records genuine rrweb events, meaningful interaction facts, technical page segments, and visible-tab screenshots on normal HTTP(S) pages. It is not an automation executor, semantic AI system, or n8n generator.

## Run

```bash
npm install
npm run lint
npm run typecheck
npm test
npm run build
npm run serve
```

In another terminal, verify the mock API:

```bash
curl http://127.0.0.1:4183/api/health
curl -X POST http://127.0.0.1:4183/api/recordings/commit \
  -H 'content-type: application/json' --data-binary @tests/fixture.json
```

Open `http://127.0.0.1:4183`, then open Chrome Extensions, enable Developer mode, choose **Load unpacked**, and select `dist/extension`. Click the TeachOnce toolbar icon to open the native Chrome Side Panel. Chrome keeps the panel next to the webpage while you switch between HTTP(S) tabs.

The extension normally self-attaches to an already-open webpage. If Chrome blocks script injection on a tab during an extension reload, reload that page once and try again. Chrome itself prohibits injection into internal pages such as `chrome://`.

## Demo flow

1. Open Gmail yourself, search `invoice`, then open the TeachOnce Side Panel, describe the workflow goal and select **Start recording**. The goal is required and is included in the evidence packet. The extension never logs you in or opens Gmail/Excel for you.
2. Interact normally. Pointer/click/input events create correlated interactions and automatic before/after evidence. Manual **Capture screen** remains available.
3. Open Excel Online yourself. A tab switch or navigation creates a new technical segment inside the current phase; it does not create a business phase.
4. Select **Phase Cut** only when the next business step begins, then continue recording.
5. Select **Finish recording**, review captures, add notes, and remove sensitive evidence.
6. Select **Export packet** to download `teachonce-capture-v3.json`; select **Submit mock packet** to send it once to the local mock API.
7. **Reset** removes the locally stored session.

## Capture v3 contract

The exported hierarchy is `Session → Phase → Attempt → Segment → Interaction`. The background service worker owns a global contiguous `sequence`, `sessionOffsetMs`, ISO timestamps, and lifecycle events. Content scripts generate stable interaction IDs and bounded accessibility target facts. Screenshots carry the same interaction ID plus a `before`, `after`, `state`, or `manual` relation. Raw rrweb arrays stay on their page segment so downstream systems do not mistake arbitrary time slices for independently replayable recordings.

The mock backend validates closed hierarchy references, timeline ordering, interaction/evidence correlations, annotations, privacy metadata, and raw rrweb arrays. Its response is a deterministic evidence preview—not semantic interpretation, an n8n flow, or executable automation. A real backend should normalize this packet into a separate semantic schema before an AI agent compiles an n8n workflow.

## Safety and evidence storage

The extension captures meaningful actions automatically: before pointer/input evidence, settled post-click/change/input evidence, and stabilized tab/navigation state evidence. It never captures mouse movement. The scheduler spaces actual `captureVisibleTab` calls by at least 500 ms and records completed, skipped, and failed outcomes in the timeline.

Chrome requires the `<all_urls>` host permission for reliable `captureVisibleTab` from a persistent Side Panel. Runtime recording covers HTTP(S) webpages and all their matching iframe contexts; Chrome-internal pages remain unavailable by browser policy. The extension never logs in, sends mail, creates a workbook, or changes your data automatically, and it sends no request until **Submit mock packet**.

rrweb masks inputs and blocks the configured private selector. Password interactions do not request automatic screenshots, but rrweb masking does **not** redact separately captured screenshots and screenshot pixel redaction is not implemented. Retained captures stay `pending_review`; remove sensitive evidence before export or submit.

For demo compatibility this spike keeps `inlineDataUrl` locally alongside a separate `evidenceRef`, MIME type, dimensions, and content hash. The `unlimitedStorage` permission prevents the demo from immediately exhausting the normal extension quota. Production must store image blobs in IndexedDB/object storage and submit authenticated evidence references rather than Base64 payloads. No full-page capture or replay/automation is included.
