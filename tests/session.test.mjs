import test from 'node:test';
import assert from 'node:assert/strict';
import {
  activeAttempt, addAnnotation, beginInteraction, completeCapture, endSegment,
  finishInteraction, packet, phaseCut, requestCapture, sanitizeInputObservation,
  sanitizeTarget, startSegment, startSession, stopSession
} from '../src/session.mjs';

const t0 = '2026-01-01T00:00:00.000Z';
const t1 = '2026-01-01T00:00:01.000Z';
const t2 = '2026-01-01T00:00:02.000Z';

test('v3 packet preserves hierarchy and an authoritative ordered timeline', () => {
  const session = startSession('Collect invoice emails', t0);
  const segment = startSegment(session, {tabId: 1, url: 'https://mail.google.com/', title: 'Inbox'}, t0);
  const interactionId = 'interaction_search';
  beginInteraction(session, {interactionId, kind: 'click', target: {tagName: 'INPUT', role: 'textbox', accessibleName: 'Search mail'}}, t1);
  const capture = requestCapture(session, {interactionId, relation: 'before', trigger: 'pointerdown'}, t1);
  completeCapture(session, capture.captureId, {mimeType: 'image/png', width: 10, height: 20, evidenceRef: 'local://cap', inlineDataUrl: 'data:image/png;base64,a'}, t1);
  finishInteraction(session, interactionId, {kind: 'click'}, t1);
  const after = requestCapture(session, {interactionId, relation: 'after', trigger: 'click-settled'}, t1);
  completeCapture(session, after.captureId, {mimeType: 'image/png', width: 10, height: 20, evidenceRef: 'local://after', inlineDataUrl: 'data:image/png;base64,b'}, t1);
  addAnnotation(session, 'interaction', interactionId, 'Use newest result', t1);
  endSegment(session, segment, 'done', t2);
  stopSession(session, t2);

  const value = packet(session);
  assert.equal(packet(session).packetId, value.packetId);
  assert.equal(value.version, 'teachonce.capture.v3');
  assert.equal(value.attempts[0].segments[0].pageInstanceId, segment.pageInstanceId);
  assert.equal(value.attempts[0].captures[0].interactionId, interactionId);
  assert.deepEqual(value.attempts[0].captures.map((item) => [item.relation, item.interactionId]), [['before', interactionId], ['after', interactionId]]);
  assert.deepEqual(value.timeline.map((event) => event.sequence), value.timeline.map((_, index) => index + 1));
  assert.ok(value.timeline.every((event) => Number.isInteger(event.sessionOffsetMs) && event.occurredAt));
  assert.equal(value.integrity.interactionCount, 1);
  assert.equal(value.integrity.captureCount, 2);
});

test('phase cut creates a business phase while segment changes stay in one attempt', () => {
  const session = startSession('Move invoices to Excel', t0);
  const gmail = startSegment(session, {tabId: 1, url: 'https://mail.google.com/'}, t0);
  const attemptId = activeAttempt(session).attemptId;
  endSegment(session, gmail, 'tab-activated', t1);
  startSegment(session, {tabId: 2, url: 'https://excel.cloud.microsoft/', reason: 'tab-activated'}, t1);
  assert.equal(session.phases.length, 1);
  assert.equal(activeAttempt(session).attemptId, attemptId);
  assert.equal(activeAttempt(session).segments.length, 2);
  phaseCut(session, t2, 'Write newest invoices');
  assert.equal(session.phases.length, 2);
  assert.notEqual(activeAttempt(session).attemptId, attemptId);
});

test('password facts and input observations never contain credential values', () => {
  const target = sanitizeTarget({tagName: 'INPUT', inputType: 'password', accessibleName: 'Real secret', visibleText: 'secret'});
  const input = sanitizeInputObservation({inputType: 'password', classification: 'credential', value: 'secret', valuePresent: true, characterCount: 6});
  assert.equal(target.accessibleName, 'Password field');
  assert.equal(target.visibleText, null);
  assert.equal(input.classification, 'credential');
  assert.equal(input.capturePolicy, 'never_capture_value');
  assert.equal('value' in input, false);
});

test('packet requires a stopped and closed session', () => {
  const session = startSession('Goal', t0);
  startSegment(session, {tabId: 1, url: 'https://mail.google.com/'}, t0);
  assert.throws(() => packet(session), /Stop recording/);
});
