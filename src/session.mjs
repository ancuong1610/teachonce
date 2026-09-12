const makeId = (prefix) => `${prefix}_${crypto.randomUUID()}`;
const iso = (value = Date.now()) => typeof value === 'string' ? value : new Date(value).toISOString();

function offset(session, occurredAt) {
  return Math.max(0, Date.parse(occurredAt) - Date.parse(session.startedAt));
}

export function timelineEvent(session, type, references = {}, payload = {}, at = Date.now()) {
  const occurredAt = iso(at);
  const event = {timelineEventId: makeId('evt'), sequence: ++session.lastSequence, sessionOffsetMs: offset(session, occurredAt), occurredAt, type, ...references, payload};
  session.timeline.push(event);
  return event;
}

function newPhase(session, title, at) {
  const phase = {phaseId: makeId('phase'), order: session.phases.length + 1, title: title || `Phase ${session.phases.length + 1}`, status: 'recording', startedAt: iso(at), endedAt: null};
  const attempt = {attemptId: makeId('attempt'), phaseId: phase.phaseId, revision: 1, status: 'recording', startedAt: phase.startedAt, endedAt: null, segments: [], interactions: [], captures: []};
  session.phases.push(phase);
  session.attempts.push(attempt);
  timelineEvent(session, 'phase.started', {phaseId: phase.phaseId}, {}, at);
  timelineEvent(session, 'attempt.started', {phaseId: phase.phaseId, attemptId: attempt.attemptId}, {revision: 1}, at);
  return {phase, attempt};
}

export function startSession(goal, at = Date.now(), options = {}) {
  if (!goal?.trim()) throw new Error('Workflow goal is required.');
  const startedAt = iso(at);
  const session = {
    sessionId: makeId('session'), packetId: makeId('packet'), status: 'recording', goal: goal.trim(), locale: options.locale || 'en-US', timezone: options.timezone || 'UTC', startedAt, finishedAt: null, lastSequence: 0,
    phases: [], attempts: [], timeline: [], annotations: [], captureCallTimes: [],
    privacy: {reviewedByUser: false, credentialsIncluded: null, allowedForAI: false, inputValuesProtected: true, screenshotReviewStatus: 'pending', screenshotRedaction: 'not_implemented'}
  };
  timelineEvent(session, 'session.started', {}, {goal: session.goal}, at);
  newPhase(session, options.firstPhaseTitle || 'Phase 1', at);
  return session;
}

export const activeAttempt = (session) => session?.attempts.find((item) => item.status === 'recording');
export const activeSegment = (attempt) => attempt?.segments.find((item) => item.status === 'recording');

export function startSegment(session, metadata, at = Date.now()) {
  const attempt = activeAttempt(session);
  if (!attempt) throw new Error('No active attempt.');
  if (activeSegment(attempt)) throw new Error('Close the active segment first.');
  const segment = {
    segmentId: makeId('segment'), attemptId: attempt.attemptId, phaseId: attempt.phaseId, tabId: metadata.tabId, pageInstanceId: makeId('page'),
    url: metadata.url, title: metadata.title || '', reason: metadata.reason || 'recording-started', status: 'recording', startedAt: iso(at), endedAt: null, fullSnapshotExpected: true, events: [], frameStreams: []
  };
  attempt.segments.push(segment);
  timelineEvent(session, 'segment.started', refs(attempt, segment), {url: segment.url, title: segment.title, reason: segment.reason, fullSnapshotExpected: true}, at);
  return segment;
}

export function endSegment(session, segment, reason = 'completed', at = Date.now()) {
  if (!segment || segment.status !== 'recording') return segment;
  segment.status = 'complete';
  segment.endedAt = iso(at);
  const attempt = session.attempts.find((item) => item.attemptId === segment.attemptId);
  timelineEvent(session, 'segment.ended', refs(attempt, segment), {reason}, at);
  return segment;
}

export function appendRrwebEvent(session, context, event) {
  const attempt = activeAttempt(session);
  const segment = activeSegment(attempt);
  if (!segment || context.sessionId !== session.sessionId || context.attemptId !== attempt.attemptId || context.segmentId !== segment.segmentId || context.pageInstanceId !== segment.pageInstanceId) return false;
  const frameId = context.frameId || 0;
  if (frameId === 0) segment.events.push(event);
  else {
    let stream = segment.frameStreams.find((item) => item.frameId === frameId);
    if (!stream) { stream = {frameId, events: []}; segment.frameStreams.push(stream); }
    stream.events.push(event);
  }
  return true;
}

export function beginInteraction(session, input, at = Date.now()) {
  const attempt = activeAttempt(session);
  const segment = activeSegment(attempt);
  if (!segment) throw new Error('No active segment.');
  if (!input.interactionId) throw new Error('interactionId is required.');
  const existing = attempt.interactions.find((item) => item.interactionId === input.interactionId);
  if (existing) return existing;
  const interaction = {
    interactionId: input.interactionId, phaseId: attempt.phaseId, attemptId: attempt.attemptId, segmentId: segment.segmentId, pageInstanceId: segment.pageInstanceId, frameId: input.frameId || 0,
    kind: input.kind || 'pointer', target: sanitizeTarget(input.target), inputObservation: sanitizeInputObservation(input.inputObservation), status: 'started', startedAt: iso(at), completedAt: null
  };
  attempt.interactions.push(interaction);
  timelineEvent(session, 'interaction.started', refs(attempt, segment, interaction), {kind: interaction.kind, target: interaction.target, inputObservation: interaction.inputObservation}, at);
  return interaction;
}

export function finishInteraction(session, interactionId, update = {}, at = Date.now()) {
  const attempt = activeAttempt(session);
  const interaction = attempt?.interactions.find((item) => item.interactionId === interactionId);
  if (!interaction || interaction.status !== 'started') return null;
  interaction.kind = update.kind || interaction.kind;
  interaction.inputObservation = sanitizeInputObservation(update.inputObservation || interaction.inputObservation);
  interaction.status = update.cancelled ? 'cancelled' : 'complete';
  interaction.completedAt = iso(at);
  const segment = attempt.segments.find((item) => item.segmentId === interaction.segmentId);
  timelineEvent(session, update.cancelled ? 'interaction.cancelled' : 'interaction.completed', refs(attempt, segment, interaction), {kind: interaction.kind, inputObservation: interaction.inputObservation}, at);
  return interaction;
}

export function requestCapture(session, input, at = Date.now()) {
  const attempt = activeAttempt(session);
  const segment = activeSegment(attempt);
  if (!segment) throw new Error('No active segment.');
  const capture = {
    captureId: makeId('capture'), phaseId: attempt.phaseId, attemptId: attempt.attemptId, segmentId: segment.segmentId, pageInstanceId: segment.pageInstanceId,
    interactionId: input.interactionId || null, frameId: input.frameId || 0, relation: input.relation || 'manual', trigger: input.trigger || 'manual', status: 'requested',
    requestedAt: iso(at), requestedSequence: null, completedAt: null, completedSequence: null, mimeType: null, width: null, height: null, contentHash: null,
    evidenceRef: null, inlineDataUrl: null, redactionStatus: 'pending_review', note: null, error: null
  };
  attempt.captures.push(capture);
  const event = timelineEvent(session, 'capture.requested', refs(attempt, segment, input.interactionId ? {interactionId: input.interactionId} : null, capture), {relation: capture.relation, trigger: capture.trigger}, at);
  capture.requestedSequence = event.sequence;
  return capture;
}

export function completeCapture(session, captureId, evidence, at = Date.now()) {
  const located = findCapture(session, captureId);
  if (!located) throw new Error('Capture not found.');
  const {attempt, segment, capture} = located;
  Object.assign(capture, {
    status: 'complete', completedAt: iso(at), mimeType: evidence.mimeType, width: evidence.width ?? null, height: evidence.height ?? null,
    contentHash: evidence.contentHash || null, evidenceRef: evidence.evidenceRef, inlineDataUrl: evidence.inlineDataUrl || null,
    url: evidence.url, title: evidence.title || '', tabId: evidence.tabId, windowId: evidence.windowId
  });
  const event = timelineEvent(session, 'capture.completed', refs(attempt, segment, capture.interactionId ? {interactionId: capture.interactionId} : null, capture), {relation: capture.relation, evidenceRef: capture.evidenceRef}, at);
  capture.completedSequence = event.sequence;
  return capture;
}

export function failCapture(session, captureId, error, status = 'failed', at = Date.now()) {
  const located = findCapture(session, captureId);
  if (!located) throw new Error('Capture not found.');
  const {attempt, segment, capture} = located;
  capture.status = status;
  capture.completedAt = iso(at);
  capture.error = String(error || 'Capture unavailable');
  const event = timelineEvent(session, status === 'skipped' ? 'capture.skipped' : 'capture.failed', refs(attempt, segment, capture.interactionId ? {interactionId: capture.interactionId} : null, capture), {relation: capture.relation, reason: capture.error}, at);
  capture.completedSequence = event.sequence;
  return capture;
}

export function addAnnotation(session, scope, targetId, text, at = Date.now()) {
  if (!['capture', 'interaction', 'phase'].includes(scope)) throw new Error('Invalid annotation scope.');
  const annotation = {annotationId: makeId('annotation'), scope, targetId, text: String(text || '').trim(), createdAt: iso(at)};
  session.annotations.push(annotation);
  timelineEvent(session, 'annotation.created', {}, {annotationId: annotation.annotationId, scope, targetId}, at);
  return annotation;
}

export function deleteAnnotation(session, annotationId, at = Date.now()) {
  const index = session.annotations.findIndex((item) => item.annotationId === annotationId);
  if (index < 0) return false;
  const [annotation] = session.annotations.splice(index, 1);
  timelineEvent(session, 'annotation.deleted', {}, {annotationId, scope: annotation.scope, targetId: annotation.targetId}, at);
  return true;
}

export function phaseCut(session, at = Date.now(), title) {
  const attempt = activeAttempt(session);
  if (!attempt) throw new Error('No active attempt.');
  const segment = activeSegment(attempt);
  if (segment) endSegment(session, segment, 'phase-cut', at);
  attempt.status = 'complete'; attempt.endedAt = iso(at);
  timelineEvent(session, 'attempt.ended', {phaseId: attempt.phaseId, attemptId: attempt.attemptId}, {reason: 'phase-cut'}, at);
  const phase = session.phases.find((item) => item.phaseId === attempt.phaseId);
  phase.status = 'complete'; phase.endedAt = iso(at);
  timelineEvent(session, 'phase.ended', {phaseId: phase.phaseId}, {reason: 'phase-cut'}, at);
  return newPhase(session, title, at);
}

export function stopSession(session, at = Date.now()) {
  const attempt = activeAttempt(session);
  if (!attempt) throw new Error('No active attempt.');
  const segment = activeSegment(attempt);
  if (segment) endSegment(session, segment, 'session-stopped', at);
  attempt.status = 'complete'; attempt.endedAt = iso(at);
  timelineEvent(session, 'attempt.ended', {phaseId: attempt.phaseId, attemptId: attempt.attemptId}, {reason: 'session-stopped'}, at);
  const phase = session.phases.find((item) => item.phaseId === attempt.phaseId);
  phase.status = 'complete'; phase.endedAt = iso(at);
  timelineEvent(session, 'phase.ended', {phaseId: phase.phaseId}, {reason: 'session-stopped'}, at);
  session.status = 'stopped'; session.finishedAt = iso(at);
  timelineEvent(session, 'session.stopped', {}, {}, at);
  return session;
}

export function sanitizeTarget(target = {}) {
  const inputType = String(target.inputType || '').toLowerCase();
  return {
    tagName: bounded(target.tagName, 32)?.toLowerCase() || null,
    role: bounded(target.role, 80),
    accessibleName: inputType === 'password' ? 'Password field' : bounded(target.accessibleName, 160),
    visibleText: inputType === 'password' ? null : bounded(target.visibleText, 240),
    inputType: inputType || null,
    selectorHints: Array.isArray(target.selectorHints) ? target.selectorHints.slice(0, 3).map((item) => bounded(item, 200)).filter(Boolean) : []
  };
}

export function sanitizeInputObservation(input) {
  if (!input) return null;
  const sensitive = input.inputType === 'password' || input.classification === 'credential';
  return {
    classification: sensitive ? 'credential' : (input.classification || 'business_literal'),
    capturePolicy: sensitive ? 'never_capture_value' : (input.capturePolicy || 'redacted_by_default'),
    valuePresent: Boolean(input.valuePresent),
    characterCount: Number.isInteger(input.characterCount) ? input.characterCount : null
  };
}

export function packet(session) {
  if (!session || session.status !== 'stopped') throw new Error('Stop recording before export or submit.');
  if (session.phases.some((item) => item.status !== 'complete') || session.attempts.some((item) => item.status !== 'complete' || item.segments.some((segment) => segment.status !== 'complete'))) throw new Error('Recording hierarchy is incomplete.');
  const rrwebEventCount = session.attempts.reduce((sum, attempt) => sum + attempt.segments.reduce((inner, segment) => inner + segment.events.length, 0), 0);
  const interactionCount = session.attempts.reduce((sum, attempt) => sum + attempt.interactions.length, 0);
  const captureCount = session.attempts.reduce((sum, attempt) => sum + attempt.captures.length, 0);
  return {
    version: 'teachonce.capture.v3', packetId: session.packetId,
    session: {sessionId: session.sessionId, goal: session.goal, locale: session.locale, timezone: session.timezone, startedAt: session.startedAt, finishedAt: session.finishedAt},
    phases: session.phases, attempts: session.attempts, timeline: session.timeline, annotations: session.annotations, privacy: session.privacy,
    integrity: {
      phaseCount: session.phases.length, attemptCount: session.attempts.length,
      segmentCount: session.attempts.reduce((sum, attempt) => sum + attempt.segments.length, 0), interactionCount, captureCount, rrwebEventCount,
      allPhasesClosed: true, errors: [], warnings: session.attempts.flatMap((attempt) => attempt.captures.filter((capture) => capture.status !== 'complete').map((capture) => `${capture.captureId}:${capture.status}`))
    }
  };
}

function bounded(value, max) {
  if (value == null) return null;
  return String(value).replace(/\s+/g, ' ').trim().slice(0, max) || null;
}

function refs(attempt, segment, interaction, capture) {
  return {
    ...(attempt ? {phaseId: attempt.phaseId, attemptId: attempt.attemptId} : {}),
    ...(segment ? {segmentId: segment.segmentId, pageInstanceId: segment.pageInstanceId, tabId: segment.tabId} : {}),
    ...(interaction ? {interactionId: interaction.interactionId} : {}),
    ...(capture ? {captureId: capture.captureId} : {})
  };
}

function findCapture(session, captureId) {
  for (const attempt of session.attempts) {
    const capture = attempt.captures.find((item) => item.captureId === captureId);
    if (capture) return {attempt, segment: attempt.segments.find((item) => item.segmentId === capture.segmentId), capture};
  }
  return null;
}
