import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {preview, validate} from '../src/server.mjs';

const valid = JSON.parse(await readFile(new URL('./fixture.json', import.meta.url), 'utf8'));
const clone = () => structuredClone(valid);

test('accepts a closed capture v3 packet and returns a deterministic non-AI preview', () => {
  assert.equal(validate(valid), null);
  const result = preview(valid);
  assert.match(result.label, /not AI interpretation/);
  assert.deepEqual(result.phaseOrder, [{order: 1, title: 'Collect invoices'}]);
  assert.deepEqual(result.counts, {timelineEvents: 12, segments: 1, interactions: 1, captures: 1, rrwebEvents: 1});
});

test('rejects wrong versions, open hierarchy, and missing rrweb arrays', () => {
  const wrong = clone(); wrong.version = 'teachonce.capture.v2';
  assert.match(validate(wrong), /v3/);
  const open = clone(); open.attempts[0].segments[0].status = 'recording';
  assert.match(validate(open), /segments must be closed/);
  const noEvents = clone(); delete noEvents.attempts[0].segments[0].events;
  assert.match(validate(noEvents), /segments must be closed/);
});

test('rejects non-contiguous ordering and dangling evidence correlations', () => {
  const order = clone(); order.timeline[3].sequence = 3;
  assert.match(validate(order), /sequence/);
  const dangling = clone(); dangling.attempts[0].captures[0].interactionId = 'interaction_missing';
  assert.match(validate(dangling), /unknown interaction/);
  const hierarchy = clone(); hierarchy.attempts[0].interactions[0].segmentId = 'segment_missing';
  assert.match(validate(hierarchy), /dangling hierarchy/);
});
