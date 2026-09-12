import {
  activeAttempt, activeSegment, addAnnotation, appendRrwebEvent, beginInteraction,
  completeCapture, deleteAnnotation, endSegment, failCapture, finishInteraction,
  packet, phaseCut, requestCapture, startSegment, startSession, stopSession, timelineEvent
} from '../session.mjs';

const KEY = 'teachonce.capture.session';
const SUBMIT_ORIGIN = __SAFE_ORIGIN__;
const MIN_CAPTURE_GAP_MS = 500;
let serial = Promise.resolve();
const enqueue = (task) => { serial = serial.then(task, task); return serial; };
let captureSerial = Promise.resolve();
const enqueueCapture = (task) => { captureSerial = captureSerial.then(task, task); return captureSerial; };
let cachedSession;
let sessionLoaded = false;
let sessionLoadPromise = null;
let persistTimer = null;

async function get() {
  if (!sessionLoaded) {
    sessionLoadPromise ||= chrome.storage.local.get(KEY).then((result) => { cachedSession = result[KEY] || null; sessionLoaded = true; });
    await sessionLoadPromise;
  }
  return cachedSession;
}
async function put(session) { cachedSession = session; sessionLoaded = true; await chrome.storage.local.set({[KEY]: session}); return session; }
function persistSoon(session) {
  cachedSession = session; sessionLoaded = true;
  clearTimeout(persistTimer);
  persistTimer = setTimeout(() => { chrome.storage.local.set({[KEY]: cachedSession}).catch(() => {}); }, 180);
}
function invalidateReview(session) {
  if (!session?.privacy) return;
  session.privacy.reviewedByUser = false;
  session.privacy.allowedForAI = false;
  session.privacy.screenshotReviewStatus = 'pending';
}
function isRecordingHost(url) { try { return ['http:', 'https:'].includes(new URL(url).protocol); } catch { return false; } }
async function allowedActiveTab() { const [tab] = await chrome.tabs.query({active: true, currentWindow: true}); if (!tab?.url || !isRecordingHost(tab.url)) throw new Error('Open a regular http(s) webpage before recording. Chrome blocks rrweb injection into internal browser pages.'); return tab; }
async function configureSidePanel(tabId, url) { await chrome.sidePanel.setOptions({tabId, path: 'sidepanel.html', enabled: Boolean(url && isRecordingHost(url))}); }
async function recorderFrameReady(tabId, frameId) {
  try {
    const result = await chrome.tabs.sendMessage(tabId, {type: 'PING_RECORDER'}, {frameId});
    return Boolean(result?.ready);
  } catch { return false; }
}

// `content_scripts` only runs when a document is created. A recording can
// switch to an already-open tab, whose document predates this extension
// reload, so it has no receiver. Verify/inject per frame at every segment
// boundary instead of assuming the initial Start attachment still applies.
async function assertRecorderFrameAttached(tab, frameId = 0) {
  if (await recorderFrameReady(tab.id, frameId)) return;
  try {
    await chrome.scripting.executeScript({target: {tabId: tab.id, frameIds: [frameId]}, files: ['content.js']});
    if (await recorderFrameReady(tab.id, frameId)) return;
  } catch { /* report one actionable error below */ }
  throw new Error(`Recorder could not attach to frame ${frameId}.`);
}

async function assertRecorderAttached(tab) {
  await assertRecorderFrameAttached(tab, 0);
}

function contextFor(session, attempt, segment, frameId = 0) {
  return {sessionId: session.sessionId, attemptId: attempt.attemptId, phaseId: attempt.phaseId, segmentId: segment.segmentId, tabId: segment.tabId, pageInstanceId: segment.pageInstanceId, frameId};
}

function validContext(session, context, sender) {
  const attempt = activeAttempt(session);
  const segment = activeSegment(attempt);
  return Boolean(segment && context?.sessionId === session.sessionId && context.attemptId === attempt.attemptId && context.segmentId === segment.segmentId && context.pageInstanceId === segment.pageInstanceId && context.tabId === sender.tab?.id && context.frameId === (sender.frameId || 0));
}

async function recordingFrames(tab) {
  try {
    const frames = await chrome.webNavigation.getAllFrames({tabId: tab.id});
    return frames.filter((frame) => isRecordingHost(frame.url)).map((frame) => frame.frameId);
  } catch { return [0]; }
}

async function attachSegment(session, tab, reason, {allowDegraded = false} = {}) {
  const attempt = activeAttempt(session);
  const segment = startSegment(session, {tabId: tab.id, url: tab.url, title: tab.title, reason});
  await put(session);
  try {
    const frameIds = await recordingFrames(tab);
    let topFrameAttached = false;
    for (const frameId of frameIds) {
      try {
        await assertRecorderFrameAttached(tab, frameId);
        await chrome.tabs.sendMessage(tab.id, {type: 'START_SEGMENT', context: contextFor(session, attempt, segment, frameId)}, {frameId});
        if (frameId === 0) topFrameAttached = true;
      } catch (error) {
        if (frameId !== 0) timelineEvent(session, 'recorder.frame_attach_failed', contextFor(session, attempt, segment, frameId), {reason: String(error?.message || error)});
      }
    }
    if (!topFrameAttached) throw new Error('top frame recorder unavailable');
  } catch (error) {
    // A phase boundary is user intent, not a technical side effect. Keep the
    // segment and explicitly record degraded evidence rather than erasing the
    // new phase when an old/reloaded content script cannot answer.
    segment.recordingStatus = 'degraded';
    segment.recordingWarning = 'rrweb recorder was unavailable for this segment; screenshots and phase boundary may still be available.';
    timelineEvent(session, 'recorder.attach_failed', contextFor(session, attempt, segment), {reason: String(error?.message || error)});
    await put(session);
    if (!allowDegraded) throw new Error('Recorder is not attached to this page. Reload the webpage once, then Start again.');
  }
  return segment;
}

async function closeCurrentSegment(session, reason) {
  const segment = activeSegment(activeAttempt(session));
  if (!segment) return;
  const tab = await chrome.tabs.get(segment.tabId).catch(() => null);
  const frameIds = tab ? await recordingFrames(tab) : [0];
  await Promise.all(frameIds.map((frameId) => chrome.tabs.sendMessage(segment.tabId, {type: 'STOP_SEGMENT'}, {frameId}).catch(() => {})));
  endSegment(session, segment, reason);
  await put(session);
}

async function ensureSegment(session, tab, reason) {
  const attempt = activeAttempt(session);
  const current = activeSegment(attempt);
  if (current?.tabId === tab.id && !current.navigationPending) return {attempt, segment: current, changed: false};
  await closeCurrentSegment(session, reason);
  const segment = await attachSegment(session, tab, reason);
  return {attempt: activeAttempt(session), segment, changed: true};
}

async function dimensions(dataUrl) {
  try {
    const blob = await (await fetch(dataUrl)).blob();
    const bitmap = await createImageBitmap(blob);
    const result = {width: bitmap.width, height: bitmap.height};
    bitmap.close();
    return result;
  } catch { return {width: null, height: null}; }
}

async function sha256(dataUrl) {
  try {
    const bytes = new TextEncoder().encode(dataUrl);
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    return `sha256:${[...new Uint8Array(digest)].map((value) => value.toString(16).padStart(2, '0')).join('')}`;
  } catch { return null; }
}

async function captureEvidence(session, tab, request) {
  const capture = requestCapture(session, request);
  await put(session);
  return executeCapture(session, tab, capture);
}

async function executeCapture(session, tab, capture) {
  const attempt = session.attempts.find((item) => item.attemptId === capture.attemptId);
  if (!attempt || capture.status !== 'requested') return capture;
  const duplicate = attempt.captures.find((item) => item.captureId !== capture.captureId && item.status === 'complete' && item.segmentId === capture.segmentId && item.interactionId === capture.interactionId && item.relation === capture.relation && item.trigger === capture.trigger);
  if (duplicate) {
    failCapture(session, capture.captureId, `duplicate-of:${duplicate.captureId}`, 'skipped');
    await put(session);
    return capture;
  }
  try {
    const [current] = await chrome.tabs.query({active: true, currentWindow: true});
    if (!current || current.id !== tab.id || current.windowId !== tab.windowId) throw new Error('Recorded tab is no longer active.');
    const now = Date.now();
    const recentCalls = (session.captureCallTimes || []).filter((calledAt) => now - calledAt < 1000);
    const lastCaptureCallAt = recentCalls.at(-1) || 0;
    const gapWait = Math.max(0, MIN_CAPTURE_GAP_MS - (now - lastCaptureCallAt));
    const windowWait = recentCalls.length >= 2 ? Math.max(0, 1000 - (now - recentCalls[0])) : 0;
    const wait = Math.max(gapWait, windowWait);
    if (wait) await new Promise((resolve) => setTimeout(resolve, wait));
    session.captureCallTimes = [...recentCalls.slice(-1), Date.now()];
    await put(session);
    const inlineDataUrl = await chrome.tabs.captureVisibleTab(current.windowId, {format: 'png'});
    const [size, contentHash] = await Promise.all([dimensions(inlineDataUrl), sha256(inlineDataUrl)]);
    completeCapture(session, capture.captureId, {
      mimeType: 'image/png', ...size, contentHash,
      evidenceRef: `local://${session.sessionId}/${capture.captureId}.png`, inlineDataUrl,
      url: current.url, title: current.title, tabId: current.id, windowId: current.windowId
    });
  } catch (error) {
    failCapture(session, capture.captureId, error.message);
  }
  await put(session);
  return capture;
}

async function captureTransitionState(session, tab, kind, trigger) {
  const interactionId = `interaction_${crypto.randomUUID()}`;
  beginInteraction(session, {interactionId, kind, target: {tagName: null, role: 'document', accessibleName: tab.title}});
  finishInteraction(session, interactionId, {kind});
  await put(session);
  await new Promise((resolve) => setTimeout(resolve, 650));
  return captureEvidence(session, tab, {interactionId, relation: 'state', trigger});
}

async function begin(goal) {
  const tab = await allowedActiveTab();
  await assertRecorderAttached(tab);
  const session = startSession(goal, Date.now(), {locale: chrome.i18n.getUILanguage(), timezone: Intl.DateTimeFormat().resolvedOptions().timeZone});
  await put(session);
  await attachSegment(session, tab, 'recording-started');
  return put(session);
}

async function cut() {
  const session = await get();
  if (!activeAttempt(session)) throw new Error('Start recording first.');
  const tab = await allowedActiveTab();
  await closeCurrentSegment(session, 'phase-cut');
  phaseCut(session);
  // Never reject the business-level phase cut merely because a page was
  // reloaded or its content script is briefly unavailable.
  await attachSegment(session, tab, 'phase-started', {allowDegraded: true});
  return put(session);
}

async function finish() {
  const session = await get();
  if (!activeAttempt(session)) throw new Error('No active recording.');
  await closeCurrentSegment(session, 'session-stopped');
  stopSession(session);
  return put(session);
}

chrome.runtime.onInstalled.addListener(async () => {
  await chrome.sidePanel.setPanelBehavior({openPanelOnActionClick: true});
  const tabs = await chrome.tabs.query({});
  await Promise.all(tabs.map((tab) => configureSidePanel(tab.id, tab.url).catch(() => {})));
});
chrome.runtime.onStartup.addListener(() => chrome.sidePanel.setPanelBehavior({openPanelOnActionClick: true}));

chrome.tabs.onUpdated.addListener((tabId, change, tab) => {
  if (change.url || change.status === 'complete') configureSidePanel(tabId, tab.url).catch(() => {});
  if (change.status === 'loading') enqueue(async () => {
    const session = await get();
    const attempt = activeAttempt(session);
    const segment = activeSegment(attempt);
    if (segment?.tabId !== tabId) return;
    segment.navigationPending = true;
    timelineEvent(session, 'page.navigation_started', {phaseId: attempt.phaseId, attemptId: attempt.attemptId, segmentId: segment.segmentId, pageInstanceId: segment.pageInstanceId, tabId}, {url: change.url || tab.url});
    await put(session);
  });
  if (change.status === 'complete' && tab.active && isRecordingHost(tab.url)) enqueue(async () => {
    const session = await get();
    if (!activeAttempt(session)) return;
    const result = await ensureSegment(session, tab, 'navigation');
    if (!result.changed) return;
    timelineEvent(session, 'page.navigation_completed', contextFor(session, result.attempt, result.segment), {url: tab.url, title: tab.title});
    await put(session);
    await captureTransitionState(session, tab, 'navigate', 'after-navigation');
  });
});

chrome.tabs.onActivated.addListener(({tabId}) => enqueue(async () => {
  const tab = await chrome.tabs.get(tabId);
  await configureSidePanel(tabId, tab.url).catch(() => {});
  const session = await get();
  if (!activeAttempt(session) || !isRecordingHost(tab.url)) return;
  const result = await ensureSegment(session, tab, 'tab-activated');
  timelineEvent(session, 'tab.activated', contextFor(session, result.attempt, result.segment), {url: tab.url, title: tab.title, createdSegment: result.changed});
  await put(session);
  if (result.changed) await captureTransitionState(session, tab, 'tab_switch', 'after-tab-switch');
}));

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  // Phase boundaries are control-plane events. They must never wait behind a
  // flood of rrweb mutations or a throttled screenshot encode.
  if (message.type === 'PHASE_CUT') {
    cut().then((session) => respond({session})).catch((error) => respond({error: error.message}));
    return true;
  }
  // rrweb is forensic evidence, not a synchronous UI command. Keep raw event
  // order, but batch persistence so a busy page cannot starve controls.
  if (message.type === 'RRWEB_EVENT') {
    get().then((session) => {
      if (validContext(session, message.context, sender)) { appendRrwebEvent(session, message.context, message.event); persistSoon(session); }
      respond({ok: true});
    }).catch((error) => respond({error: error.message}));
    return true;
  }
  if (['INTERACTION_STARTED', 'INTERACTION_COMPLETED', 'INTERACTION_CANCELLED'].includes(message.type)) {
    get().then((session) => {
      if (!validContext(session, message.context, sender)) return respond({skipped: true, reason: 'stale-context'});
      if (message.type === 'INTERACTION_STARTED') beginInteraction(session, {...message.interaction, frameId: message.context.frameId});
      if (message.type === 'INTERACTION_COMPLETED') finishInteraction(session, message.interactionId, {kind: message.kind, inputObservation: message.inputObservation});
      if (message.type === 'INTERACTION_CANCELLED') finishInteraction(session, message.interactionId, {cancelled: true});
      persistSoon(session); respond({ok: true});
    }).catch((error) => respond({error: error.message}));
    return true;
  }
  if (message.type === 'RECORDER_FRAME_READY') {
    get().then((session) => {
      if (validContext(session, message.context, sender)) {
        timelineEvent(session, 'recorder.frame_ready', message.context, {url: message.url || sender.url || null});
        persistSoon(session);
      }
      respond({ok: true});
    }).catch((error) => respond({error: error.message}));
    return true;
  }
  if (message.type === 'CAPTURE_EVIDENCE') {
    get().then((session) => {
      if (!validContext(session, message.context, sender)) return respond({skipped: true, reason: 'stale-context'});
      const capture = requestCapture(session, {interactionId: message.interactionId, frameId: message.context.frameId, relation: message.relation, trigger: message.trigger});
      persistSoon(session);
      enqueueCapture(() => executeCapture(session, sender.tab, capture)).catch(() => {});
      respond({accepted: true, captureId: capture.captureId});
    }).catch((error) => respond({error: error.message}));
    return true;
  }
  enqueue(async () => {
    try {
      if (message.type === 'GET_STATE') return respond({session: await get()});
      if (message.type === 'START') return respond({session: await begin(message.goal)});
      if (message.type === 'STOP') return respond({session: await finish()});
      if (message.type === 'RESET') { clearTimeout(persistTimer); cachedSession = null; sessionLoaded = true; await chrome.storage.local.remove(KEY); return respond({ok: true}); }

      const session = await get();
      if (message.type === 'RRWEB_EVENT') {
        if (validContext(session, message.context, sender)) { appendRrwebEvent(session, message.context, message.event); await put(session); }
        return respond({ok: true});
      }
      if (['INTERACTION_STARTED', 'INTERACTION_COMPLETED', 'INTERACTION_CANCELLED', 'CAPTURE_EVIDENCE'].includes(message.type)) {
        if (!validContext(session, message.context, sender)) return respond({skipped: true, reason: 'stale-context'});
        if (message.type === 'INTERACTION_STARTED') beginInteraction(session, message.interaction);
        if (message.type === 'INTERACTION_COMPLETED') finishInteraction(session, message.interactionId, {kind: message.kind, inputObservation: message.inputObservation});
        if (message.type === 'INTERACTION_CANCELLED') finishInteraction(session, message.interactionId, {cancelled: true});
        if (message.type === 'CAPTURE_EVIDENCE') await captureEvidence(session, sender.tab, {interactionId: message.interactionId, relation: message.relation, trigger: message.trigger});
        await put(session);
        return respond({ok: true});
      }
      if (message.type === 'CAPTURE') {
        if (!activeAttempt(session)) throw new Error('Start recording first.');
        const tab = await allowedActiveTab();
        await ensureSegment(session, tab, 'manual-capture');
        await captureEvidence(session, tab, {relation: 'manual', trigger: 'manual'});
        return respond({session});
      }
      if (message.type === 'DELETE_CAPTURE') {
        let removed = null;
        for (const attempt of session?.attempts || []) {
          const index = attempt.captures.findIndex((item) => item.captureId === message.captureId);
          if (index >= 0) {
            removed = attempt.captures[index];
            removed.status = 'removed'; removed.inlineDataUrl = null; removed.evidenceRef = null; removed.contentHash = null; removed.redactionStatus = 'removed_by_user';
            timelineEvent(session, 'capture.removed', {phaseId: removed.phaseId, attemptId: removed.attemptId, segmentId: removed.segmentId, pageInstanceId: removed.pageInstanceId, interactionId: removed.interactionId, captureId: removed.captureId}, {reason: 'user-review'});
          }
        }
        if (!removed) throw new Error('Capture not found.');
        for (const annotation of [...session.annotations].filter((item) => item.scope === 'capture' && item.targetId === message.captureId)) deleteAnnotation(session, annotation.annotationId);
        invalidateReview(session); await put(session); return respond({session});
      }
      if (message.type === 'UPDATE_CAPTURE_NOTE') {
        const capture = session?.attempts.flatMap((attempt) => attempt.captures).find((item) => item.captureId === message.captureId);
        if (!capture) throw new Error('Capture not found.');
        for (const annotation of [...session.annotations].filter((item) => item.scope === 'capture' && item.targetId === message.captureId)) deleteAnnotation(session, annotation.annotationId);
        capture.note = String(message.note || '').trim() || null;
        if (capture.note) addAnnotation(session, 'capture', capture.captureId, capture.note);
        invalidateReview(session); await put(session); return respond({session});
      }
      if (message.type === 'UPDATE_PHASE_NOTE') {
        const phase = session?.phases.find((item) => item.phaseId === message.phaseId);
        if (!phase) throw new Error('Phase not found.');
        for (const annotation of [...session.annotations].filter((item) => item.scope === 'phase' && item.targetId === message.phaseId)) deleteAnnotation(session, annotation.annotationId);
        phase.note = String(message.note || '').trim() || null;
        if (phase.note) addAnnotation(session, 'phase', phase.phaseId, phase.note);
        invalidateReview(session); await put(session); return respond({session});
      }
      if (message.type === 'SET_REVIEW_APPROVAL') {
        if (session?.status !== 'stopped') throw new Error('Finish recording before approving evidence.');
        session.privacy.reviewedByUser = Boolean(message.approved);
        session.privacy.allowedForAI = Boolean(message.approved);
        session.privacy.screenshotReviewStatus = message.approved ? 'user_reviewed' : 'pending';
        timelineEvent(session, 'privacy.review_updated', {}, {reviewedByUser: session.privacy.reviewedByUser, allowedForAI: session.privacy.allowedForAI});
        await put(session); return respond({session});
      }
      if (message.type === 'EXPORT_PACKET') return respond({packet: packet(session)});
      if (message.type === 'SUBMIT') {
        if (!session.privacy.reviewedByUser || !session.privacy.allowedForAI) throw new Error('Review the evidence and approve it for backend/AI before submitting.');
        const body = packet(session);
        const response = await fetch(`${SUBMIT_ORIGIN}/api/recordings/commit`, {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(body)});
        return respond({result: await response.json(), ok: response.ok});
      }
    } catch (error) { respond({error: error.message}); }
  });
  return true;
});
