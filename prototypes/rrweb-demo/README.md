# rrweb Recorder Prototype

This prototype demonstrates privacy-first browser recording and replay for TeachOnce.

## What it includes

- Start and stop recording.
- In-memory rrweb event storage.
- Session replay inside the page.
- JSON export for debugging.
- Masking of all input values with `maskAllInputs`.
- Masking of text inside `.rr-mask` elements.
- Blocking of complete `.rr-block` regions.
- Ignoring input changes inside `.rr-ignore` elements.

## Install and run

```bash
cd prototypes/rrweb-demo
npm install
npm run dev
```

Open the local URL printed by Vite. Then:

1. Press **Start recording**.
2. Fill in the example form and click some task buttons.
3. Press **Stop**.
4. Press **Replay** to inspect the captured session.
5. Optionally press **Export JSON** to inspect the sanitized events.

## Privacy configuration

The recorder is initialized with:

```ts
record({
  emit(event) {
    events.push(event);
  },
  maskAllInputs: true,
  maskTextClass: 'rr-mask',
  blockClass: 'rr-block',
  ignoreClass: 'rr-ignore',
});
```

Use the following markers in application UI:

```html
<section class="rr-block">Never record this region</section>
<p class="rr-mask">Record structure but mask this text</p>
<input class="rr-ignore" />
```

`rr-ignore` suppresses input events; it does not remove an element from the initial DOM snapshot. Use `rr-block` when the entire region must be absent from the recording, and use `maskAllInputs` for form values.

## Important limitation

rrweb records the page in which its recorder script runs. This prototype records only the TeachOnce demo page. Recording actions across third-party sites requires a browser extension or approved instrumentation on each target application.

## Production notes

- Do not upload recordings before a user-facing privacy review.
- Keep recording data in memory or local encrypted storage until approved.
- Add retention and deletion controls.
- Never record credentials, authentication pages, or unrestricted company screens.
- Treat exported session JSON as potentially sensitive.

