import { record } from '@rrweb/record';
import { Replayer } from '@rrweb/replay';
import type { eventWithTime } from '@rrweb/types';
import '@rrweb/replay/dist/style.css';
import './style.css';

const app = document.querySelector<HTMLDivElement>('#app');

if (!app) {
  throw new Error('App root was not found.');
}

app.innerHTML = `
  <main class="shell">
    <header class="hero">
      <p class="eyebrow">TeachOnce Prototype</p>
      <h1>Recorder Lab</h1>
      <p class="intro">
        Record a short task, review the number of captured events, and replay it.
        Sensitive form values are masked before rrweb emits them.
      </p>
    </header>

    <section class="control-panel rr-block" aria-labelledby="controls-title">
      <div>
        <p class="section-label" id="controls-title">Recording controls</p>
        <p id="status" class="status" data-state="idle">Ready to record</p>
      </div>
      <div class="controls">
        <button id="start" class="button button-primary" type="button">Start recording</button>
        <button id="stop" class="button" type="button" disabled>Stop</button>
        <button id="replay" class="button" type="button" disabled>Replay</button>
        <button id="export" class="button" type="button" disabled>Export JSON</button>
        <button id="clear" class="button button-quiet" type="button" disabled>Clear</button>
      </div>
      <p class="event-count"><strong id="event-count">0</strong> events captured</p>
    </section>

    <section class="workspace" aria-labelledby="task-title">
      <div class="workspace-heading">
        <div>
          <p class="section-label">Example task</p>
          <h2 id="task-title">Prepare a daily report</h2>
        </div>
        <span class="privacy-badge">Privacy mode: strict</span>
      </div>

      <div class="form-grid">
        <label>
          Report name
          <input type="text" placeholder="Daily sales report" />
        </label>

        <label>
          Recipient email
          <input type="email" placeholder="manager@example.com" />
        </label>

        <label>
          Approval threshold
          <input type="number" placeholder="10000" />
        </label>

        <label>
          Reporting team
          <select>
            <option>Sales</option>
            <option>Operations</option>
            <option>Finance</option>
          </select>
        </label>
      </div>

      <label class="wide-field">
        Workflow note
        <textarea rows="4" placeholder="Describe what should happen when the report arrives"></textarea>
      </label>

      <div class="demo-actions">
        <button class="task-button" type="button" data-action="validate">Validate report</button>
        <button class="task-button" type="button" data-action="prepare">Prepare update</button>
        <button class="task-button" type="button" data-action="notify">Notify manager</button>
      </div>

      <div class="privacy-examples">
        <article>
          <span>Masked text</span>
          <p class="rr-mask">Customer: Anna Schmidt — Account 847293</p>
        </article>
        <article class="rr-block">
          <span>Blocked region</span>
          <p>Confidential company content is replaced by a placeholder.</p>
        </article>
        <article>
          <span>Ignored input event</span>
          <label>
            Local-only note
            <input class="rr-ignore" type="text" placeholder="This change is not recorded" />
          </label>
        </article>
      </div>

      <p id="task-result" class="task-result" aria-live="polite">Perform a task while recording.</p>
    </section>

    <section class="replay-section" aria-labelledby="replay-title">
      <div class="workspace-heading">
        <div>
          <p class="section-label">Session preview</p>
          <h2 id="replay-title">Replay</h2>
        </div>
      </div>
      <div id="replay-root" class="replay-root">
        <p>The recording will appear here after you press Replay.</p>
      </div>
    </section>
  </main>
`;

const elements = {
  start: getButton('start'),
  stop: getButton('stop'),
  replay: getButton('replay'),
  export: getButton('export'),
  clear: getButton('clear'),
  eventCount: getElement('event-count'),
  status: getElement('status'),
  replayRoot: getElement('replay-root'),
  taskResult: getElement('task-result'),
};

let events: eventWithTime[] = [];
let stopRecording: (() => void) | undefined;
let replayer: Replayer | undefined;

elements.start.addEventListener('click', startSession);
elements.stop.addEventListener('click', stopSession);
elements.replay.addEventListener('click', replaySession);
elements.export.addEventListener('click', exportSession);
elements.clear.addEventListener('click', clearSession);

document.querySelectorAll<HTMLButtonElement>('[data-action]').forEach((button) => {
  button.addEventListener('click', () => {
    const label = button.textContent?.trim() ?? 'Task action';
    elements.taskResult.textContent = `${label} completed at ${new Date().toLocaleTimeString()}.`;
  });
});

function startSession(): void {
  if (stopRecording) {
    return;
  }

  destroyReplay();
  events = [];
  updateEventCount();

  const stopFn = record({
    emit(event) {
      events.push(event);
      updateEventCount();
    },
    maskAllInputs: true,
    maskTextClass: 'rr-mask',
    blockClass: 'rr-block',
    ignoreClass: 'rr-ignore',
    collectFonts: false,
  });

  if (!stopFn) {
    setStatus('Recorder could not start', 'error');
    return;
  }

  stopRecording = stopFn;
  elements.start.disabled = true;
  elements.stop.disabled = false;
  elements.replay.disabled = true;
  elements.export.disabled = true;
  elements.clear.disabled = true;
  setStatus('Recording in progress', 'recording');
}

function stopSession(): void {
  if (!stopRecording) {
    return;
  }

  stopRecording();
  stopRecording = undefined;
  elements.start.disabled = false;
  elements.stop.disabled = true;
  elements.replay.disabled = events.length === 0;
  elements.export.disabled = events.length === 0;
  elements.clear.disabled = events.length === 0;
  setStatus('Recording stopped — ready to review', 'ready');
}

function replaySession(): void {
  if (events.length === 0) {
    return;
  }

  destroyReplay();
  elements.replayRoot.replaceChildren();

  replayer = new Replayer(events, {
    root: elements.replayRoot,
    skipInactive: true,
    showWarning: true,
    mouseTail: true,
  });

  replayer.play();
}

function exportSession(): void {
  if (events.length === 0) {
    return;
  }

  const blob = new Blob([JSON.stringify(events, null, 2)], {
    type: 'application/json',
  });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');

  anchor.href = url;
  anchor.download = `teachonce-session-${new Date().toISOString()}.json`;
  anchor.click();
  URL.revokeObjectURL(url);
}

function clearSession(): void {
  destroyReplay();
  events = [];
  elements.replayRoot.innerHTML = '<p>The recording will appear here after you press Replay.</p>';
  elements.replay.disabled = true;
  elements.export.disabled = true;
  elements.clear.disabled = true;
  updateEventCount();
  setStatus('Ready to record', 'idle');
}

function destroyReplay(): void {
  if (replayer) {
    replayer.destroy();
    replayer = undefined;
  }
}

function updateEventCount(): void {
  elements.eventCount.textContent = String(events.length);
}

function setStatus(message: string, state: string): void {
  elements.status.textContent = message;
  elements.status.dataset.state = state;
}

function getElement(id: string): HTMLElement {
  const element = document.getElementById(id);

  if (!element) {
    throw new Error(`Missing element: ${id}`);
  }

  return element;
}

function getButton(id: string): HTMLButtonElement {
  const element = getElement(id);

  if (!(element instanceof HTMLButtonElement)) {
    throw new Error(`Element is not a button: ${id}`);
  }

  return element;
}
