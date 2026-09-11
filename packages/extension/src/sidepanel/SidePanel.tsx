import { useEffect, useMemo, useState } from "react";

import {
  Icon,
  type ExtensionMessage,
  type LivePhase,
  type RecordedSession,
  type RecorderState,
} from "@teachonce/shared";

import {
  DASHBOARD_URL,
  ENABLED_STORAGE_KEY,
  SESSION_STORAGE_KEY,
  STATE_STORAGE_KEY,
} from "../config";

const IDLE: RecorderState = {
  status: "idle",
  eventCount: 0,
  phaseCount: 0,
  captureCount: 0,
  startedAt: null,
  countdownValue: 0,
  countdownLabel: "",
  phases: [],
  activePhaseId: null,
  workflowName: "Untitled task",
};

interface Ack {
  ok: boolean;
  error?: string;
}

async function send(msg: ExtensionMessage): Promise<Ack> {
  try {
    const res = (await chrome.runtime.sendMessage(msg)) as Ack | undefined;
    return res ?? { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

function fmt(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export function SidePanel() {
  const [state, setState] = useState<RecorderState>(IDLE);
  const [hasSession, setHasSession] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [enabled, setEnabled] = useState(true);
  const [, setTick] = useState(0);

  useEffect(() => {
    void chrome.storage.local
      .get([STATE_STORAGE_KEY, SESSION_STORAGE_KEY, ENABLED_STORAGE_KEY])
      .then((v) => {
        setState((v[STATE_STORAGE_KEY] as RecorderState) ?? IDLE);
        setHasSession(Boolean(v[SESSION_STORAGE_KEY]));
        setEnabled(v[ENABLED_STORAGE_KEY] !== false);
      });
    const onChange = (changes: Record<string, chrome.storage.StorageChange>, area: string) => {
      if (area !== "local") return;
      if (changes[STATE_STORAGE_KEY])
        setState((changes[STATE_STORAGE_KEY].newValue as RecorderState) ?? IDLE);
      if (changes[SESSION_STORAGE_KEY])
        setHasSession(Boolean(changes[SESSION_STORAGE_KEY].newValue));
      if (changes[ENABLED_STORAGE_KEY])
        setEnabled(changes[ENABLED_STORAGE_KEY].newValue !== false);
    };
    chrome.storage.onChanged.addListener(onChange);
    return () => chrome.storage.onChanged.removeListener(onChange);
  }, []);

  const recording = state.status !== "idle";

  // Keep the live duration moving.
  useEffect(() => {
    if (!recording) return;
    const id = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(id);
  }, [recording]);

  // Follow the phase being recorded unless the user picked another one.
  useEffect(() => {
    setSelectedId((cur) => {
      if (cur && state.phases.some((p) => p.id === cur)) return cur;
      return state.activePhaseId ?? state.phases[0]?.id ?? null;
    });
  }, [state.phases, state.activePhaseId]);

  const mode: "start" | "review" = recording || state.phases.length ? "review" : "start";

  const totalMs = useMemo(() => {
    if (recording && state.startedAt) return Date.now() - state.startedAt;
    return state.phases.reduce((a, p) => a + p.durationMs, 0);
  }, [recording, state.startedAt, state.phases]);

  const totalCaptures = state.phases.reduce((a, p) => a + p.captureCount, 0);

  /**
   * Turning the recorder off unmounts the overlay in every tab. Stop first, so a
   * live recording is closed cleanly rather than losing its content script.
   */
  async function toggleEnabled() {
    const next = !enabled;
    setError(null);
    if (!next && recording) await send({ type: "TEACHONCE_STOP" });
    await chrome.storage.local.set({ [ENABLED_STORAGE_KEY]: next });
  }

  async function start() {
    setError(null);
    if (!enabled) {
      setError("The recorder is off. Switch it on to record.");
      return;
    }
    setBusy(true);
    const res = await send({ type: "TEACHONCE_START", workflowName: name || undefined });
    setBusy(false);
    if (!res.ok) setError(res.error ?? "Could not start recording.");
  }

  async function sendToDashboard() {
    const v = await chrome.storage.local.get(SESSION_STORAGE_KEY);
    const session = v[SESSION_STORAGE_KEY] as RecordedSession | undefined;
    if (!session) return;
    try {
      const json = JSON.stringify(session, null, 2);
      const bytes = new TextEncoder().encode(json);
      let bin = "";
      bytes.forEach((b) => (bin += String.fromCharCode(b)));
      await chrome.downloads.download({
        url: "data:application/json;base64," + btoa(bin),
        filename: `teachonce-session-${session.id}.json`,
        saveAs: false,
      });
    } catch {
      /* downloads can be blocked; the dashboard tab below is the real handoff */
    }
    await chrome.tabs.create({ url: `${DASHBOARD_URL}/library?handoff=${session.id}` });
  }

  return (
    <div className="sp">
      <header className="sp__head">
        <span className="sp__mark" />
        <span className="sp__brand">TeachOnce</span>
        <span className="sp__sub">· Side Panel</span>
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          aria-label="Recorder overlay"
          className={`sp__switch${enabled ? " sp__switch--on" : ""}`}
          title={
            enabled
              ? "Recorder is on — click to remove the overlay from every tab"
              : "Recorder is off — no overlay on any tab"
          }
          onClick={() => void toggleEnabled()}
        >
          <span className="sp__switchTrack">
            <span className="sp__switchThumb" />
          </span>
          <span className="sp__switchLabel">{enabled ? "On" : "Off"}</span>
        </button>
        <button className="sp__close" aria-label="Close" onClick={() => window.close()}>
          <Icon name="close" size={15} />
        </button>
      </header>

      {mode === "start" ? (
        <div className="sp__body">
          <div className="sp__titleBlock">
            <h1 className="sp__title">Record a task</h1>
            <p className="sp__lead">
              Name the task, then start. A toolbar appears at the top of the active
              tab and every step lands here as a phase.
            </p>
          </div>

          <div className="sp__form">
            <label className="sp__label" htmlFor="wf">
              Task name
            </label>
            <input
              id="wf"
              className="sp__input"
              placeholder="e.g. Add a new team member"
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void start()}
            />
            {error && (
              <p className="sp__error">
                <Icon name="info" size={13} /> {error}
              </p>
            )}
            <button className="sp__cta" disabled={busy} onClick={() => void start()}>
              <Icon name="record" size={15} /> {busy ? "Starting…" : "Start recording"}
            </button>
            <p className="sp__note">
              Inputs are masked and blocked regions are skipped before anything is
              stored.
            </p>
          </div>
        </div>
      ) : (
        <>
          <div className="sp__titleBlock">
            <div className="sp__titleRow">
              <h1 className="sp__title">Review phases</h1>
              <span className="sp__count">{state.phases.length} phases</span>
            </div>
            <p className="sp__lead">
              {recording
                ? "Rename or re-record a phase while you work."
                : "Choose a phase to rename or re-record before sending."}
            </p>
          </div>

          <div className="sp__body">
            {error && (
              <p className="sp__error">
                <Icon name="info" size={13} /> {error}
              </p>
            )}

            <ul className="sp__phases">
              {state.phases.map((p) => (
                <PhaseCard
                  key={p.id}
                  phase={p}
                  selected={p.id === selectedId}
                  counting={state.status === "countdown" && p.id === selectedId}
                  countdownValue={state.countdownValue}
                  onSelect={() => setSelectedId(p.id)}
                  onRename={(title) => void send({ type: "TEACHONCE_RENAME_PHASE", id: p.id, title })}
                  onReRecord={() => void send({ type: "TEACHONCE_RERECORD", phaseId: p.id })}
                  onCancel={() => void send({ type: "TEACHONCE_CANCEL_RERECORD" })}
                />
              ))}
            </ul>

            <p className="sp__hint">
              <Icon name="info" size={14} />
              Phases will be converted into modular test steps inside the Test Lab tab.
            </p>
          </div>

          <footer className="sp__foot">
            <div className="sp__footRow">
              <span className="sp__footMeta">
                <b>
                  {state.phases.length} {state.phases.length === 1 ? "phase" : "phases"}
                </b>{" "}
                · {totalCaptures} {totalCaptures === 1 ? "capture" : "captures"} ·{" "}
                {fmt(totalMs)}
              </span>
              {recording ? (
                <span className="sp__pill sp__pill--rec">
                  <span className="sp__pillDot" /> Recording
                </span>
              ) : (
                <span className="sp__pill sp__pill--ready">
                  <span className="sp__pillDot" /> Ready to send
                </span>
              )}
            </div>

            {recording ? (
              <button className="sp__cta" onClick={() => void send({ type: "TEACHONCE_STOP" })}>
                <Icon name="stop" size={15} /> Stop recording
              </button>
            ) : (
              <button
                className="sp__cta"
                disabled={!hasSession}
                onClick={() => void sendToDashboard()}
              >
                Done — Send {state.phases.length} phases <Icon name="arrow-right" size={15} />
              </button>
            )}
            <p className="sp__footNote">
              {recording
                ? "Stop when the task is finished — nothing is sent until you do."
                : "TeachOnce will process and assemble the phases after sending."}
            </p>
          </footer>
        </>
      )}
    </div>
  );
}

function PhaseCard({
  phase,
  selected,
  counting,
  countdownValue,
  onSelect,
  onRename,
  onReRecord,
  onCancel,
}: {
  phase: LivePhase;
  selected: boolean;
  counting: boolean;
  countdownValue: number;
  onSelect: () => void;
  onRename: (title: string) => void;
  onReRecord: () => void;
  onCancel: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(phase.title);
  useEffect(() => setDraft(phase.title), [phase.title]);

  const thumb = phase.thumbs[phase.thumbs.length - 1];

  return (
    <li className={`sp__phase${selected ? " sp__phase--selected" : ""}`}>
      <button type="button" className="sp__phaseTop" onClick={onSelect}>
        <span className="sp__num">{phase.index}</span>

        <span className="sp__phaseText">
          {editing ? (
            <input
              className="sp__renameInput"
              autoFocus
              value={draft}
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={() => {
                setEditing(false);
                if (draft.trim() && draft !== phase.title) onRename(draft.trim());
              }}
              onKeyDown={(e) => {
                e.stopPropagation();
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                if (e.key === "Escape") {
                  setDraft(phase.title);
                  setEditing(false);
                }
              }}
            />
          ) : (
            <span className="sp__phaseTitle">{phase.title}</span>
          )}
          <span className="sp__phaseMeta">
            {fmt(phase.durationMs)} · {phase.captureCount}{" "}
            {phase.captureCount === 1 ? "capture" : "captures"}
          </span>
        </span>

        {selected ? (
          <span className="sp__selected">
            <Icon name="check" size={13} /> Selected
          </span>
        ) : (
          <Icon name="chevron-right" size={15} className="sp__chev" />
        )}

        <span className="sp__thumb">
          {thumb ? <img src={thumb} alt="" /> : <span className="sp__thumbEmpty" />}
        </span>
      </button>

      {selected && (
        <>
          <span className="sp__phaseDivider" />
          {counting ? (
            <div className="sp__reRow">
              <span className="sp__reText">
                <span className="sp__pillDot" /> Re-recording in {countdownValue || 3}…
              </span>
              <button className="sp__link" onClick={onCancel}>
                Cancel
              </button>
            </div>
          ) : (
            <div className="sp__phaseActions">
              <button className="sp__phaseBtn" onClick={() => setEditing(true)}>
                <Icon name="pencil" size={14} /> Rename
              </button>
              <button className="sp__phaseBtn" onClick={onReRecord}>
                <Icon name="refresh" size={14} /> Re-record
              </button>
            </div>
          )}
        </>
      )}
    </li>
  );
}
