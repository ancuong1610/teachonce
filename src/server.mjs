import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('.', import.meta.url));
const config = JSON.parse(await readFile(new URL('../config/recorder.json', import.meta.url), 'utf8'));
const port = Number(new URL(config.safeOrigin).port);
const types = {'.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8'};

export function validate(value) {
  if (!value || value.version !== 'teachonce.capture.v3') return 'Expected a TeachOnce capture v3 packet.';
  if (!value.session?.sessionId || !value.session?.goal || !value.session?.startedAt || !value.session?.finishedAt) return 'Session metadata is incomplete.';
  if (!Array.isArray(value.phases) || !Array.isArray(value.attempts) || !Array.isArray(value.timeline) || !Array.isArray(value.annotations)) return 'Packet collections are incomplete.';
  if (!value.phases.length || !value.attempts.length || !value.timeline.length) return 'Packet must contain phases, attempts, and timeline evidence.';

  const phaseIds = uniqueIds(value.phases, 'phaseId');
  if (!phaseIds) return 'Phase IDs must be present and unique.';
  if (value.phases.some((phase) => phase.status !== 'complete' || !phase.endedAt)) return 'All phases must be closed.';

  const attemptIds = uniqueIds(value.attempts, 'attemptId');
  if (!attemptIds) return 'Attempt IDs must be present and unique.';
  const segmentIds = new Set();
  const pageIds = new Set();
  const interactionIds = new Set();
  const captureIds = new Set();
  for (const attempt of value.attempts) {
    if (!phaseIds.has(attempt.phaseId)) return `Attempt ${attempt.attemptId} references an unknown phase.`;
    if (attempt.status !== 'complete' || !attempt.endedAt) return 'All attempts must be closed.';
    if (!Array.isArray(attempt.segments) || !Array.isArray(attempt.interactions) || !Array.isArray(attempt.captures)) return `Attempt ${attempt.attemptId} collections are incomplete.`;
    for (const segment of attempt.segments) {
      if (!segment.segmentId || segmentIds.has(segment.segmentId)) return 'Segment IDs must be present and unique.';
      segmentIds.add(segment.segmentId);
      if (!segment.pageInstanceId || pageIds.has(segment.pageInstanceId)) return 'Page instance IDs must be present and unique.';
      pageIds.add(segment.pageInstanceId);
      if (segment.attemptId !== attempt.attemptId || segment.phaseId !== attempt.phaseId) return `Segment ${segment.segmentId} has dangling hierarchy references.`;
      if (segment.status !== 'complete' || !segment.endedAt || !Array.isArray(segment.events)) return 'All segments must be closed with raw rrweb event arrays.';
    }
    for (const interaction of attempt.interactions) {
      if (!interaction.interactionId || interactionIds.has(interaction.interactionId)) return 'Interaction IDs must be present and unique.';
      interactionIds.add(interaction.interactionId);
      if (interaction.attemptId !== attempt.attemptId || interaction.phaseId !== attempt.phaseId || !segmentIds.has(interaction.segmentId) || !pageIds.has(interaction.pageInstanceId)) return `Interaction ${interaction.interactionId} has dangling hierarchy references.`;
      if (!['complete', 'cancelled'].includes(interaction.status)) return `Interaction ${interaction.interactionId} is still open.`;
    }
    for (const capture of attempt.captures) {
      if (!capture.captureId || captureIds.has(capture.captureId)) return 'Capture IDs must be present and unique.';
      captureIds.add(capture.captureId);
      if (capture.attemptId !== attempt.attemptId || capture.phaseId !== attempt.phaseId || !segmentIds.has(capture.segmentId) || !pageIds.has(capture.pageInstanceId)) return `Capture ${capture.captureId} has dangling hierarchy references.`;
      if (capture.interactionId && !interactionIds.has(capture.interactionId)) return `Capture ${capture.captureId} references an unknown interaction.`;
      if (!['complete', 'failed', 'skipped', 'removed'].includes(capture.status) || !capture.requestedSequence || !capture.completedSequence) return `Capture ${capture.captureId} has an invalid lifecycle.`;
      if (capture.status === 'complete' && (!capture.evidenceRef || !capture.mimeType)) return `Capture ${capture.captureId} is missing evidence metadata.`;
    }
  }

  const eventIds = uniqueIds(value.timeline, 'timelineEventId');
  if (!eventIds) return 'Timeline event IDs must be present and unique.';
  for (let index = 0; index < value.timeline.length; index += 1) {
    const event = value.timeline[index];
    if (event.sequence !== index + 1) return 'Timeline sequence must be unique, contiguous, and strictly increasing.';
    if (!Number.isFinite(event.sessionOffsetMs) || !event.occurredAt || !event.type) return `Timeline event ${event.sequence} is incomplete.`;
    if (event.phaseId && !phaseIds.has(event.phaseId)) return `Timeline event ${event.sequence} references an unknown phase.`;
    if (event.attemptId && !attemptIds.has(event.attemptId)) return `Timeline event ${event.sequence} references an unknown attempt.`;
    if (event.segmentId && !segmentIds.has(event.segmentId)) return `Timeline event ${event.sequence} references an unknown segment.`;
    if (event.pageInstanceId && !pageIds.has(event.pageInstanceId)) return `Timeline event ${event.sequence} references an unknown page.`;
    if (event.interactionId && !interactionIds.has(event.interactionId)) return `Timeline event ${event.sequence} references an unknown interaction.`;
    if (event.captureId && !captureIds.has(event.captureId)) return `Timeline event ${event.sequence} references an unknown capture.`;
  }

  for (const annotation of value.annotations) {
    const validTarget = annotation.scope === 'phase' ? phaseIds.has(annotation.targetId) : annotation.scope === 'interaction' ? interactionIds.has(annotation.targetId) : annotation.scope === 'capture' ? captureIds.has(annotation.targetId) : false;
    if (!annotation.annotationId || !validTarget) return `Annotation ${annotation.annotationId || '(missing ID)'} has an invalid target.`;
  }
  if (!value.privacy || !value.integrity) return 'Privacy and integrity summaries are required.';
  return null;
}

function uniqueIds(items, field) {
  const ids = new Set();
  for (const item of items) {
    if (!item?.[field] || ids.has(item[field])) return null;
    ids.add(item[field]);
  }
  return ids;
}

export function preview(value) {
  return {
    label: 'Deterministic evidence preview — not AI interpretation, an n8n flow, or executable automation',
    phaseOrder: [...value.phases].sort((a, b) => a.order - b.order).map((phase) => ({order: phase.order, title: phase.title})),
    counts: {
      timelineEvents: value.timeline.length,
      segments: value.attempts.reduce((sum, attempt) => sum + attempt.segments.length, 0),
      interactions: value.attempts.reduce((sum, attempt) => sum + attempt.interactions.length, 0),
      captures: value.attempts.reduce((sum, attempt) => sum + attempt.captures.length, 0),
      rrwebEvents: value.attempts.reduce((sum, attempt) => sum + attempt.segments.reduce((inner, segment) => inner + segment.events.length, 0), 0)
    }
  };
}

export function createServer() { return http.createServer(async (req, res) => {
  if (req.method === 'GET' && req.url === '/api/health') { res.writeHead(200, {'content-type': 'application/json'}); return res.end(JSON.stringify({ok: true, service: 'teachonce-spike-mock-api'})); }
  if (req.method === 'POST' && req.url === '/api/recordings/commit') {
    let body = '';
    for await (const chunk of req) body += chunk;
    try {
      const input = JSON.parse(body);
      const error = validate(input);
      if (error) { res.writeHead(400, {'content-type': 'application/json'}); return res.end(JSON.stringify({error})); }
      res.writeHead(200, {'content-type': 'application/json'});
      return res.end(JSON.stringify({accepted: true, preview: preview(input)}));
    } catch { res.writeHead(400, {'content-type': 'application/json'}); return res.end(JSON.stringify({error: 'Invalid JSON'})); }
  }
  const pathname = req.url === '/' ? '/index.html' : req.url;
  if (!pathname.startsWith('/') || pathname.includes('..')) { res.writeHead(404); return res.end(); }
  try { const path = join(root, 'demo', pathname); const data = await readFile(path); res.writeHead(200, {'content-type': types[extname(path)] || 'application/octet-stream'}); res.end(data); } catch { res.writeHead(404); res.end('Not found'); }
}); }

if (process.argv[1] === fileURLToPath(import.meta.url)) createServer().listen(port, '127.0.0.1', () => console.log(`Demo and mock API: ${config.safeOrigin}`));
