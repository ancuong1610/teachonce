const KEY = 'teachonce.capture.session';
const output = document.querySelector('#output');
const status = document.querySelector('#status');
const phaseReview = document.querySelector('#phase-review');
const goal = document.querySelector('#goal');
const count = document.querySelector('#capture-count');
const approval = document.querySelector('#review-approval');

function render(session, message = '') {
  if (!session) {
    status.textContent = 'Open any website, describe the goal, then Start.';
    count.textContent = '0'; phaseReview.replaceChildren(empty()); approval.checked = false; approval.disabled = true; output.textContent = message; return;
  }
  if (session.goal) goal.value = session.goal;
  approval.disabled = session.status !== 'stopped'; approval.checked = Boolean(session.privacy?.reviewedByUser && session.privacy?.allowedForAI);
  const attempts = session.attempts || [];
  const images = attempts.flatMap((attempt) => attempt.captures || []).filter((capture) => capture.status !== 'removed');
  const segments = attempts.flatMap((attempt) => attempt.segments || []);
  const rrwebEvents = segments.reduce((total, segment) => total + (segment.events || []).length, 0);
  const interactions = attempts.reduce((total, attempt) => total + (attempt.interactions || []).length, 0);
  const active = session.phases.at(-1);
  status.textContent = `${session.status}: Phase ${session.phases.length}${active?.title ? ` (${active.title})` : ''}, ${interactions} actions, ${rrwebEvents} rrweb events, ${images.length} captures`;
  count.textContent = String(images.length);
  phaseReview.replaceChildren(...(session.phases.length ? session.phases.map((phase, index) => phaseCard(session, phase, index)) : [empty()]));
  output.textContent = message;
}

function empty() { const node = document.createElement('p'); node.className = 'empty'; node.textContent = 'Captures from meaningful actions will appear here.'; return node; }
function phaseCard(session, phase, index) {
  const attempt = (session.attempts || []).find((item) => item.phaseId === phase.phaseId);
  const captures = (attempt?.captures || []).filter((item) => item.status !== 'removed');
  const interactionCount = (attempt?.interactions || []).length;
  const section = document.createElement('details'); section.className = 'phase-card'; section.open = phase.status === 'recording' || index === 0;
  const summary = document.createElement('summary');
  const heading = document.createElement('span'); heading.className = 'phase-heading'; heading.textContent = `${phase.order}. ${phase.title}`;
  const meta = document.createElement('span'); meta.className = 'phase-meta'; meta.textContent = `${interactionCount} actions · ${captures.length} capture${captures.length === 1 ? '' : 's'} · ${phase.status}`;
  summary.append(heading, meta);
  const body = document.createElement('div'); body.className = 'phase-body';
  const note = document.createElement('textarea'); note.className = 'phase-note'; note.placeholder = 'Add a phase note or business rule for AI…'; note.value = phase.note || '';
  const save = document.createElement('button'); save.className = 'save-phase-note'; save.textContent = 'Save phase note'; save.onclick = () => send('UPDATE_PHASE_NOTE', null, note.value, null, phase.phaseId);
  body.append(note, save);
  if (captures.length) body.append(...captures.map(captureCard)); else { const noCapture = document.createElement('p'); noCapture.className = 'empty phase-empty'; noCapture.textContent = 'No screen evidence in this phase yet.'; body.append(noCapture); }
  section.append(summary, body); return section;
}
function captureCard(capture) {
  const card = document.createElement('article'); card.className = 'capture';
  if (capture.inlineDataUrl) { const image = document.createElement('img'); image.src = capture.inlineDataUrl; image.alt = `Screen capture: ${capture.title || capture.url}`; card.append(image); }
  const meta = document.createElement('p'); meta.className = 'capture-meta'; meta.textContent = `${capture.relation} · ${capture.trigger} · ${capture.status} · ${new Date(capture.completedAt || capture.requestedAt).toLocaleTimeString()}`;
  const note = document.createElement('textarea'); note.className = 'capture-note'; note.placeholder = 'Add review note or business rule…'; note.value = capture.note || '';
  const actions = document.createElement('div'); actions.className = 'capture-actions';
  const save = document.createElement('button'); save.textContent = 'Save note'; save.onclick = () => send('UPDATE_CAPTURE_NOTE', capture.captureId, note.value);
  const remove = document.createElement('button'); remove.className = 'remove'; remove.textContent = 'Remove'; remove.onclick = () => send('DELETE_CAPTURE', capture.captureId);
  actions.append(save, remove); card.append(meta, note, actions); return card;
}
async function send(type, captureId, note, approved, phaseId) {
  if (type === 'START' && !goal.value.trim()) { output.textContent = 'Describe the workflow goal before recording.'; goal.focus(); return; }
  const result = await chrome.runtime.sendMessage({type, captureId, note, approved, phaseId, goal: goal.value});
  if (result.error) { output.textContent = result.error; return; }
  if (type === 'EXPORT_PACKET' && result.packet) { const url = URL.createObjectURL(new Blob([JSON.stringify(result.packet, null, 2)], {type: 'application/json'})); const anchor = document.createElement('a'); anchor.href = url; anchor.download = 'teachonce-capture-v3.json'; anchor.click(); URL.revokeObjectURL(url); }
  render(result.session, result.result?.preview?.label || '');
  if (type !== 'EXPORT_PACKET') render((await chrome.runtime.sendMessage({type: 'GET_STATE'})).session);
}
document.querySelectorAll('button[data-action]').forEach((button) => button.addEventListener('click', () => send(button.dataset.action)));
approval.addEventListener('change', () => send('SET_REVIEW_APPROVAL', null, null, approval.checked));
chrome.storage.onChanged.addListener((changes, area) => { if (area === 'local' && changes[KEY]) render(changes[KEY].newValue); });
send('GET_STATE');
