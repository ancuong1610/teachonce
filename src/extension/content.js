import { record } from '@rrweb/record';

let stop = null;
let context = null;
let currentInteraction = null;
let inputTimer = null;
let settleTimer = null;
let settleHardTimer = null;
let pendingAfter = null;
const inflight = new Set();
const bounded = (value, limit) => value == null ? null : String(value).replace(/\s+/g, ' ').trim().slice(0, limit) || null;

function post(type, payload = {}) {
  if (!context) return Promise.resolve({skipped: true});
  let request;
  try {
    request = Promise.resolve(chrome.runtime.sendMessage({type, context, ...payload}));
  } catch {
    // Chrome leaves old content-script listeners in the page after an extension
    // reload, but invalidates their runtime object. Retire this stale instance.
    context = null;
    return Promise.resolve({skipped: true, reason: 'extension-context-invalidated'});
  }
  inflight.add(request);
  request.catch((error) => {
    if (String(error?.message || error).includes('Extension context invalidated')) context = null;
  }).finally(() => inflight.delete(request));
  return request;
}

function targetSnapshot(element) {
  if (!(element instanceof Element)) return {};
  const inputType = element instanceof HTMLInputElement ? element.type.toLowerCase() : null;
  const password = inputType === 'password';
  const aria = element.getAttribute('aria-label');
  const labelled = element.getAttribute('aria-labelledby')?.split(/\s+/).map((id) => document.getElementById(id)?.textContent).filter(Boolean).join(' ');
  const accessibleName = password ? 'Password field' : bounded(aria || labelled || element.getAttribute('title') || element.getAttribute('placeholder') || element.textContent, 160);
  const selectorHints = [];
  if (element.id) selectorHints.push(`#${CSS.escape(element.id)}`);
  if (aria && !password) selectorHints.push(`[aria-label=${JSON.stringify(aria.slice(0, 120))}]`);
  const role = element.getAttribute('role');
  if (role) selectorHints.push(`[role=${JSON.stringify(role)}]`);
  return {tagName: element.tagName, role: bounded(role, 80), accessibleName, visibleText: password ? null : bounded(element.textContent, 240), inputType, selectorHints};
}

function inputObservation(element) {
  const inputType = element instanceof HTMLInputElement ? element.type.toLowerCase() : null;
  const credential = inputType === 'password';
  const textLength = credential ? null : String(element.value ?? element.textContent ?? '').length;
  return {
    inputType,
    classification: credential ? 'credential' : 'business_literal',
    capturePolicy: credential ? 'never_capture_value' : 'redacted_by_default',
    valuePresent: credential ? Boolean(element.value) : textLength > 0,
    characterCount: textLength
  };
}

function semanticTarget(element) {
  if (!(element instanceof Element)) return null;
  return element.closest('a,button,input,textarea,select,[contenteditable="true"],[role="button"],[role="link"],[role="menuitem"],[role="checkbox"],[role="switch"],[role="option"],[role="tab"],[role="gridcell"],[role="combobox"],[role="textbox"]');
}

function isEditableTarget(element) {
  return element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement || element?.isContentEditable;
}

function needsBeforeEvidence(element, kind) {
  // Typing gets one finalized screenshot; click-to-focus must not create a
  // before/after pair that says nothing about the business workflow.
  if (kind !== 'pointer' || isEditableTarget(element)) return false;
  return Boolean(element?.matches?.('a,button,[role="button"],[role="link"],[role="menuitem"],[role="tab"]'));
}

function beginInteraction(element, kind = 'pointer') {
  const interactionId = `interaction_${crypto.randomUUID()}`;
  currentInteraction = {interactionId, element, kind};
  const target = targetSnapshot(element);
  post('INTERACTION_STARTED', {interaction: {interactionId, kind, target}}).then(() => {
    if (target.inputType !== 'password' && needsBeforeEvidence(element, kind)) post('CAPTURE_EVIDENCE', {interactionId, relation: 'before', trigger: 'pointerdown'});
  });
  return currentInteraction;
}

function ensureInteraction(element, kind) {
  if (currentInteraction?.element === element) return currentInteraction;
  return beginInteraction(element, kind);
}

function completeInteraction(interaction, kind, element) {
  if (!interaction) return;
  post('INTERACTION_COMPLETED', {
    interactionId: interaction.interactionId,
    kind,
    inputObservation: kind === 'input' || kind === 'change' ? inputObservation(element) : null
  });
}

function scheduleAfter(interaction, trigger) {
  pendingAfter = {interactionId: interaction.interactionId, trigger};
  clearTimeout(settleTimer);
  settleTimer = window.setTimeout(flushAfter, 650);
  if (!settleHardTimer) settleHardTimer = window.setTimeout(flushAfter, 1800);
}

function flushAfter() {
  clearTimeout(settleTimer); clearTimeout(settleHardTimer);
  settleTimer = null; settleHardTimer = null;
  const pending = pendingAfter; pendingAfter = null;
  if (pending) post('CAPTURE_EVIDENCE', {interactionId: pending.interactionId, relation: 'after', trigger: pending.trigger});
}

function finishInput(element, trigger) {
  const interaction = ensureInteraction(element, 'input');
  completeInteraction(interaction, interaction.kind, element);
  if (!(element instanceof HTMLInputElement && element.type.toLowerCase() === 'password')) scheduleAfter(interaction, trigger);
  currentInteraction = null;
}

new MutationObserver(() => {
  if (pendingAfter) {
    clearTimeout(settleTimer);
    settleTimer = window.setTimeout(flushAfter, 650);
  }
}).observe(document.documentElement, {childList: true, subtree: true, attributes: true, characterData: true});

document.addEventListener('pointerdown', (event) => {
  const target = semanticTarget(event.target);
  if (target) beginInteraction(target, 'pointer');
}, true);
document.addEventListener('click', (event) => {
  const target = semanticTarget(event.target);
  if (!target) return;
  const interaction = ensureInteraction(target, 'click');
  completeInteraction(interaction, 'click', target);
  if (!isEditableTarget(target) && !(target instanceof HTMLInputElement && target.type.toLowerCase() === 'password')) scheduleAfter(interaction, 'click-settled');
  currentInteraction = null;
}, true);
document.addEventListener('beforeinput', (event) => {
  if (isEditable(event.target)) ensureInteraction(event.target, event.inputType === 'insertFromPaste' ? 'paste' : 'input');
}, true);
document.addEventListener('change', (event) => {
  const interaction = ensureInteraction(event.target, 'change');
  completeInteraction(interaction, 'change', event.target);
  scheduleAfter(interaction, 'change-settled');
  currentInteraction = null;
}, true);
document.addEventListener('input', (event) => {
  if (!isEditable(event.target)) return;
  ensureInteraction(event.target, 'input');
  clearTimeout(inputTimer);
  inputTimer = window.setTimeout(() => finishInput(event.target, 'input-idle'), 850);
}, true);
document.addEventListener('blur', (event) => {
  if (!isEditable(event.target)) return;
  clearTimeout(inputTimer);
  finishInput(event.target, 'input-finalized');
}, true);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && isEditable(event.target)) {
    clearTimeout(inputTimer);
    finishInput(event.target, 'input-enter');
  } else if (event.key === 'Enter') {
    const target = semanticTarget(event.target);
    if (!target) return;
    const interaction = beginInteraction(target, 'keyboard');
    completeInteraction(interaction, 'keyboard', target);
    scheduleAfter(interaction, 'keyboard-enter-settled');
    currentInteraction = null;
  }
}, true);
document.addEventListener('submit', (event) => {
  const interaction = beginInteraction(event.target, 'submit');
  completeInteraction(interaction, 'submit', event.target);
  scheduleAfter(interaction, 'form-submit-settled');
  currentInteraction = null;
}, true);
window.addEventListener('beforeunload', () => {
  if (currentInteraction) post('INTERACTION_CANCELLED', {interactionId: currentInteraction.interactionId, reason: 'page-unload'});
});

function isEditable(element) {
  return element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement || element?.isContentEditable;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  // Use sendResponse instead of Promise return values: it works consistently
  // across the Chrome versions used by unpacked MV3 extensions.
  if (message.type === 'PING_RECORDER') { sendResponse({ready: true}); return; }
  if (message.type === 'START_SEGMENT') {
    stop?.(); context = message.context; currentInteraction = null;
    stop = record({emit(event) { post('RRWEB_EVENT', {event}); }, maskAllInputs: true, blockSelector: __PRIVATE_SELECTOR__});
    // Acknowledge every frame. Without this response Chrome rejects the
    // sendMessage promise even though the listener ran, which made later
    // phase attachment appear to fail and hid the real frame state.
    post('RECORDER_FRAME_READY', {url: location.href});
    sendResponse({ready: true, frameId: context.frameId});
    return;
  }
  if (message.type === 'STOP_SEGMENT') {
    clearTimeout(inputTimer); clearTimeout(settleTimer); clearTimeout(settleHardTimer);
    if (currentInteraction) post('INTERACTION_CANCELLED', {interactionId: currentInteraction.interactionId, reason: 'segment-ended'});
    currentInteraction = null; pendingAfter = null; stop?.(); stop = null; context = null;
    sendResponse({drained: true, pendingMessages: inflight.size});
  }
});
