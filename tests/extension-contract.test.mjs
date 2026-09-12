import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const content = await readFile(new URL('../src/extension/content.js', import.meta.url), 'utf8');
const background = await readFile(new URL('../src/extension/background.js', import.meta.url), 'utf8');

test('content runtime masks inputs and emits correlated interaction evidence', () => {
  assert.match(content, /maskAllInputs:\s*true/);
  assert.match(content, /interactionId/);
  assert.match(content, /relation:\s*'before'/);
  assert.match(content, /relation:\s*'after'/);
  assert.match(content, /never_capture_value/);
  assert.match(content, /extension-context-invalidated/);
  assert.match(content, /Extension context invalidated/);
  assert.doesNotMatch(content, /displayValue/);
});

test('background owns ordered v3 lifecycle and capture failures', () => {
  assert.match(background, /teachonce\.capture\.v3|packet\(session\)/);
  assert.match(background, /page\.navigation_started/);
  assert.match(background, /page\.navigation_completed/);
  assert.match(background, /captureTransitionState/);
  assert.match(background, /MIN_CAPTURE_GAP_MS\s*=\s*500/);
  assert.match(background, /failCapture/);
  assert.match(background, /chrome\.scripting\.executeScript/);
});
