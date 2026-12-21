import { useCallback, useEffect, useMemo, useState } from "react";

import {
  Icon,
  type ExtensionMessage,
  type LivePhase,
  type RecorderState,
  type SidebarState,
} from "@teachonce/shared";

import {
  ENABLED_STORAGE_KEY,
  NOTICE_STORAGE_KEY,
  SAVED_SESSION_ID_KEY,
  SEND_STATE_STORAGE_KEY,
  STATE_STORAGE_KEY,
} from "../config";
import { listCaptures } from "../recordingDb";
import { IDLE_SEND_STATE, type SendState } from "../sendFlow";
import { normalizeStaleSendingState } from "../sessionStorage";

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

/**
 * Phase Review Sidebar — Figma 36:237.
 *
 * `recording` is the one key beyond the six Figma variants. The set has no
 * live-recording frame, but a session can be running while the panel is open
 * and the panel must be able to end it, so Stop lives here rather than only on
 * the injected toolbar. Raised as an open decision in docs/handover.md.
 */
type PanelState = SidebarState | "recording";

interface StateSpec {
  /** Fixed Header title. `%n` is the phase count, `%p` the phase being re-recorded. */
  title: string;
  description: string;
  /** Left-hand status text on the footer summary row. */
  status: string;
  tone: "neutral" | "good" | "bad";
  cta: string;
  cta_state: "enabled" | "disabled" | "busy";
  /** A notice pinned under the last card, inside the scrolling list. */
  banner?: { tone: "error" | "success"; text: string };
}

/* 36:237 — copy and footer read off all six frames, not paraphrased. */
const SPECS: Record<PanelState, StateSpec> = {
  reviewing: {
    title: "Review your phases",
    description: "Choose a phase to edit or re-record before reviewing captures.",
    status: "Review needed",
    tone: "neutral",
    cta: "Done — Review %n phases",
    cta_state: "disabled",
  },
  ready: {
    title: "Review your phases",
    description: "Ready to inspect and redact captures before anything is sent.",
    status: "Ready to review",
    tone: "good",
    cta: "Done — Review %n phases",
    cta_state: "enabled",
  },
  sending: {
    title: "Sending workflow…",
    description: "Keep this tab open while TeachOnce prepares the workflow.",
    status: "Processing",
    tone: "neutral",
    cta: "Sending…",
    cta_state: "busy",
  },
  failed: {
    title: "Couldn't send workflow",
    description:
      "Your reviewed phases are safe. Check the connection and try again.",
    status: "Send failed",
    tone: "bad",
    cta: "Retry sending",
    cta_state: "enabled",
    banner: { tone: "error", text: "No phases were lost" },
  },
  sent: {
    title: "Workflow ready",
    description: "All %n reviewed phases were saved successfully.",
    status: "Saved",
    tone: "good",
    cta: "View workflow",
    cta_state: "enabled",
    banner: { tone: "success", text: "%n phases saved · Ready to test" },
  },
  "re-recording": {
    title: "Re-recording Phase %p",
    description:
      "Repeat only this phase. Earlier and later phases stay unchanged.",
    status: "Recording",
    tone: "neutral",
    cta: "Finish re-recording",
    cta_state: "enabled",
  },
  /* Not drawn by 36:237. Copy written to match the register of the six. */
  recording: {
    title: "Recording your task",
    description:
      "Phases appear here as you work. Stop when the task is finished.",
    status: "Recording",
    tone: "neutral",
    cta: "Stop recording",
    cta_state: "enabled",
  },
};

/**
 * A phase the recorder named for itself, which nobody has looked at yet.
 * This is what separates Reviewing from Ready: the design shows a disabled CTA
 * in Reviewing without saying what unlocks it, so the gate is spelled out here
 * rather than left implicit. Flagged for the team.
 */
const AUTO_TITLE = /^(Phase \d+|Open the first screen)$/;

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

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function SidePanel() {
  const [state, setState] = useState<RecorderState>(IDLE);
  const [hasSession, setHasSession] = useState(false);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sessionThumbsByPhase, setSessionThumbsByPhase] = useState<
    Record<string, string[]>
  >({});
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  /* A phase counts as checked once the user has opened its card or renamed it.
     The first real run (npm run demo:e2e) got stuck here: Send was disabled
     until every phase was renamed, and nothing said so. */
  const [checked, setChecked] = useState<Set<string>>(() => new Set());
  const [enabled, setEnabled] = useState(true);
  const [sendState, setSendState] = useState<SendState>(IDLE_SEND_STATE);
  const [notice, setNotice] = useState<string | null>(null);
  const [, setTick] = useState(0);

  useEffect(() => {
    const loadThumbs = async (id: string | null) => {
      if (!id) {
        setHasSession(false);
        setSessionId(null);
        setSessionThumbsByPhase({});
        return;
      }
      setHasSession(true);
      setSessionId(id);
      try {
        const captures = await listCaptures(id);
        const map: Record<string, string[]> = {};
        for (const c of captures) {
          (map[c.phaseId] ??= []).push(c.thumb);
        }
        setSessionThumbsByPhase(map);
      } catch {
        setSessionThumbsByPhase({});
      }
    };

    void chrome.storage.local
      .get([
        STATE_STORAGE_KEY,
        SAVED_SESSION_ID_KEY,
        ENABLED_STORAGE_KEY,
        SEND_STATE_STORAGE_KEY,
        NOTICE_STORAGE_KEY,
      ])
      .then((v) => {
        setState((v[STATE_STORAGE_KEY] as RecorderState) ?? IDLE);
        void loadThumbs((v[SAVED_SESSION_ID_KEY] as string | undefined) ?? null);
        setEnabled(v[ENABLED_STORAGE_KEY] !== false);
        setNotice((v[NOTICE_STORAGE_KEY] as string) ?? null);
        const storedSend = (v[SEND_STATE_STORAGE_KEY] as SendState) ?? IDLE_SEND_STATE;
        const stale = normalizeStaleSendingState(storedSend);
        if (stale) {
          setSendState(stale);
          void chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: stale });
        } else {
          setSendState(storedSend);
        }
      });
    const onChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      area: string,
    ) => {
      if (area !== "local") return;
      if (changes[STATE_STORAGE_KEY])
        setState(
          (changes[STATE_STORAGE_KEY].newValue as RecorderState) ?? IDLE,
        );
      if (changes[SAVED_SESSION_ID_KEY])
        void loadThumbs((changes[SAVED_SESSION_ID_KEY].newValue as string | undefined) ?? null);
      if (changes[ENABLED_STORAGE_KEY])
        setEnabled(changes[ENABLED_STORAGE_KEY].newValue !== false);
      if (changes[NOTICE_STORAGE_KEY])
        setNotice((changes[NOTICE_STORAGE_KEY].newValue as string) ?? null);
      if (changes[SEND_STATE_STORAGE_KEY])
        setSendState(
          (changes[SEND_STATE_STORAGE_KEY].newValue as SendState) ??
            IDLE_SEND_STATE,
        );
    };
    chrome.storage.onChanged.addListener(onChange);
    return () => chrome.storage.onChanged.removeListener(onChange);
  }, []);

  // Recover if a "sending" state becomes stale while the panel stays open.
  useEffect(() => {
    if (sendState.phase !== "sending") return;
    const id = window.setInterval(() => {
      const stale = normalizeStaleSendingState(sendState);
      if (stale) {
        setSendState(stale);
        void chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: stale });
      }
    }, 1000);
    return () => window.clearInterval(id);
  }, [sendState]);

  const recording = state.status !== "idle";
  const counting = state.status === "countdown";

  // Keep the live duration moving.
  useEffect(() => {
    if (!recording) return;
    const id = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(id);
  }, [recording]);

  /* While recording, follow the phase being recorded into. Once the session is
     over, 36:53 opens on the first phase — the one the user reviews first —
     rather than the last one the recorder touched. Either way an explicit pick
     wins. */
  useEffect(() => {
    setSelectedId((cur) => {
      if (cur && state.phases.some((p) => p.id === cur)) return cur;
      const live = state.status !== "idle";
      return (live ? state.activePhaseId : null) ?? state.phases[0]?.id ?? null;
    });
  }, [state.phases, state.activePhaseId, state.status]);

  useEffect(() => {
    if (recording || !selectedId) return;
    setChecked((prev) =>
      prev.has(selectedId) ? prev : new Set(prev).add(selectedId),
    );
  }, [recording, selectedId]);

  /* A new recording starts the review over. */
  useEffect(() => {
    if (recording) {
      setChecked(new Set());
    }
  }, [recording]);

  const relevantSendState =
    sessionId &&
    (sendState.phase === "sending" || sendState.phase === "sent") &&
    sendState.sessionId !== sessionId
      ? IDLE_SEND_STATE
      : sessionId &&
          sendState.phase === "failed" &&
          sendState.sessionId &&
          sendState.sessionId !== sessionId
        ? IDLE_SEND_STATE
        : sendState;

  const sendPhase = relevantSendState.phase;
  const uploadOutcome =
    relevantSendState.phase === "sent" ? relevantSendState.outcome : null;
  const handoffUrl =
    relevantSendState.phase === "sent" ? relevantSendState.handoffUrl : null;
  const sendError =
    relevantSendState.phase === "failed" ? relevantSendState.error : null;

  const mode: "start" | "review" =
    recording || (hasSession && state.phases.length > 0) ? "review" : "start";

  const totalMs = useMemo(() => {
    if (recording && state.startedAt) return Date.now() - state.startedAt;
    return state.phases.reduce((a, p) => a + p.durationMs, 0);
  }, [recording, state.startedAt, state.phases]);

  const totalCaptures = state.phases.reduce((a, p) => a + p.captureCount, 0);
  const isChecked = (p: LivePhase) =>
    checked.has(p.id) || !AUTO_TITLE.test(p.title);
  const checkedCount = state.phases.filter(isChecked).length;
  const needsReview = checkedCount < state.phases.length;

  /* Order matters: a re-record countdown outranks the send lifecycle, and a
     live recording outranks "reviewing" — you cannot review what is still being
     recorded. */
  const panel: PanelState = counting
    ? "re-recording"
    : recording
      ? "recording"
      : sendPhase !== "idle"
        ? sendPhase
        : needsReview || !hasSession
          ? "reviewing"
          : "ready";

  const rePhase = state.phases.find((p) => p.id === state.activePhaseId);
  const spec = SPECS[panel];
  const fill = (t: string) =>
    t
      .replace("%n", String(state.phases.length))
      .replace("%p", String(rePhase?.index ?? 1));
  const ctaLabel = fill(spec.cta);
  /* Only 36:53 (Reviewing) draws a selected card. Everywhere else the list is
     flat, so selection is suppressed rather than carried over. */
  const selectable = panel === "reviewing" || panel === "recording";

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
    const res = await send({
      type: "TEACHONCE_START",
      workflowName: name || undefined,
    });
    setBusy(false);
    if (!res.ok) setError(res.error ?? "Could not start recording.");
  }

  const openReview = useCallback(async () => {
    setError(null);
    try {
      const store = await chrome.storage.local.get(SAVED_SESSION_ID_KEY);
      const id = store[SAVED_SESSION_ID_KEY] as string | undefined;
      if (!id) {
        setError("No recorded session found in the browser. Record a task first.");
        return;
      }
      const reviewUrl = chrome.runtime.getURL(
        `src/review/index.html?session=${encodeURIComponent(id)}`,
      );
      await chrome.tabs.create({ url: reviewUrl });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  function onPrimary() {
    switch (panel) {
      case "recording":
      case "re-recording":
        void send({ type: "TEACHONCE_STOP" });
        break;
      case "ready":
      case "failed":
        void openReview();
        break;
      case "sent":
        if (handoffUrl) void chrome.tabs.create({ url: handoffUrl });
        break;
      default:
        break;
    }
  }

  if (mode === "start") {
    return (
      <div className="sp">
        <Header
          phaseCount={0}
          enabled={enabled}
          onToggle={() => void toggleEnabled()}
          title="Record a task"
          description="Name the task, then start. A toolbar appears at the top of the active tab and every step lands here as a phase."
        />

        <div className="sp__body sp__body--form">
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
          {(error || notice) && (
            <p className="sp__error">
              <Icon name="info" size={13} /> {error ?? notice}
            </p>
          )}
          <p className="sp__note">
            Inputs are masked and blocked regions are skipped before anything is
            stored.
          </p>
        </div>

        <footer className="sp__foot">
          <div className="sp__summary">
            <span className="sp__summaryLeft">Nothing recorded yet</span>
            <span className="sp__status" data-tone="neutral">
              Ready
            </span>
          </div>
          <button
            className="sp__send"
            disabled={busy}
            onClick={() => void start()}
          >
            <Icon name="record" size={15} />{" "}
            {busy ? "Starting…" : "Start recording"}
          </button>
        </footer>
      </div>
    );
  }

  const headerTitle = fill(spec.title);
  const headerDescription =
    panel === "sent" && uploadOutcome?.kind === "uploaded"
      ? `All ${state.phases.length} reviewed phases were sent.`
      : fill(spec.description);
  const bannerTone = spec.banner?.tone;
  const bannerText =
    panel === "sent" && uploadOutcome?.kind === "uploaded"
      ? `Sent · ${state.phases.length} phases saved`
      : spec.banner
        ? fill(spec.banner.text)
        : "";
  const bannerError = error ?? sendError;
  const statusText = spec.status;
  const statusTone = spec.tone;

  return (
    <div className="sp">
      <Header
        phaseCount={state.phases.length}
        enabled={enabled}
        onToggle={() => void toggleEnabled()}
        title={headerTitle}
        description={headerDescription}
      />

      <div className="sp__body">
        {notice && (
          <p className="sp__error" role="status">
            <Icon name="info" size={13} /> {notice}
          </p>
        )}
        {error && !spec.banner && (
          <p className="sp__error">
            <Icon name="info" size={13} /> {error}
          </p>
        )}
        {state.hosts && state.hosts.length > 0 && (
          <p className="sp__note" data-testid="included-sites">
            Sites included: {state.hosts.join(", ")}
          </p>
        )}

        <ul className="sp__list">
          {state.phases.map((p) => {
            const isReRecording = counting && p.id === state.activePhaseId;
            const phaseWithThumbs: LivePhase =
              p.thumbs.length > 0
                ? p
                : { ...p, thumbs: sessionThumbsByPhase[p.id] ?? [] };
            return (
              <PhaseCard
                key={p.id}
                phase={phaseWithThumbs}
                selected={selectable && p.id === selectedId && !isReRecording}
                /* Completed 33:76 means reviewed, not merely finished: every
                   chip is grey in 36:53 and green in 36:107, and the only thing
                   that changed between those two frames is the review. */
                completed={isChecked(p)}
                reRecording={isReRecording}
                /* 149:1009 — untouched rows drop to 60 % during a re-record. */
                dimmed={counting && !isReRecording}
                onSelect={() => setSelectedId(p.id)}
                onRename={(title) =>
                  void send({ type: "TEACHONCE_RENAME_PHASE", id: p.id, title })
                }
              />
            );
          })}

          {/* 147:383 / 148:407 pin the outcome notice under the last card, inside
              the list, not under the button. 195:5: each carries its own icon. */}
          {spec.banner && (
            <li
              className="sp__banner"
              data-tone={bannerTone}
              role="status"
            >
              <Icon
                name={bannerTone === "error" ? "info" : "check"}
                size={13}
              />
              <span>
                {bannerTone === "error" && bannerError ? `${bannerError} · ` : ""}
                {bannerText}
              </span>
            </li>
          )}
        </ul>
      </div>

      <footer className="sp__foot">
        <div className="sp__summary">
          <span className="sp__summaryLeft">
            {plural(state.phases.length, "phase")} ·{" "}
            {plural(totalCaptures, "image")} · {fmt(totalMs)}
          </span>
          <span className="sp__status" data-tone={statusTone}>
            {statusTone === "bad" && <Icon name="info" size={12} />}
            {panel === "reviewing" && state.phases.length > 0
              ? `${statusText} · ${checkedCount} of ${state.phases.length}`
              : statusText}
          </span>
        </div>

        {/* Send Progress 285:2599 — 380x4 above the action. There is no progress
            signal to report, so the bar sweeps rather than claiming a
            percentage; the design's 55 % is a static mock. */}
        {panel === "sending" && (
          <div className="sp__progress" role="progressbar" aria-label="Sending">
            <span className="sp__progressBar" />
          </div>
        )}

        <button
          className="sp__send"
          data-busy={spec.cta_state === "busy" || undefined}
          disabled={spec.cta_state !== "enabled"}
          onClick={onPrimary}
        >
          {/* No frame in 36:237 puts an icon on this button — not the arrow on
              Ready, not an external-link on Sent. The label carries it. */}
          {ctaLabel}
        </button>

        {panel === "reviewing" && state.phases.length > 0 && (
          <p className="sp__footHint">
            Open each phase to check it — Review unlocks when all are checked.
          </p>
        )}
      </footer>
    </div>
  );
}

/** Fixed Header 36:108 — h128, brand row / title / description. */
function Header({
  phaseCount,
  enabled,
  onToggle,
  title,
  description,
}: {
  phaseCount: number;
  enabled: boolean;
  onToggle: () => void;
  title: string;
  description: string;
}) {
  return (
    <header className="sp__head">
      <div className="sp__brandRow">
        <span className="sp__brand">TeachOnce</span>
        <span className="sp__brandRight">
          {phaseCount > 0 && (
            <span className="sp__count">{plural(phaseCount, "phase")}</span>
          )}
          {/* Not in 36:237. Turning the overlay off has to be reachable from
              somewhere, and the panel is the only surface that outlives it. */}
          <button
            type="button"
            role="switch"
            aria-checked={enabled}
            aria-label="Recorder overlay"
            className="sp__switch"
            data-on={enabled || undefined}
            title={
              enabled
                ? "Recorder is on — click to remove the overlay from every tab"
                : "Recorder is off — no overlay on any tab"
            }
            onClick={onToggle}
          >
            <span className="sp__switchTrack">
              <span className="sp__switchThumb" />
            </span>
            <span className="sp__switchLabel">{enabled ? "On" : "Off"}</span>
          </button>
        </span>
      </div>
      <h1 className="sp__title">{title}</h1>
      <p className="sp__desc">{description}</p>
    </header>
  );
}

/**
 * Phase Card 33:94 — Default 33:53 · Selected 33:62 · Completed 33:76 ·
 * Re-recording 33:85.
 *
 * The set has no Hover variant, so none is invented here; selection is the only
 * pointer affordance. Heights are minimums rather than the fixed 92/142, so a
 * long phase title wraps instead of being clipped.
 */
function PhaseCard({
  phase,
  selected,
  completed,
  reRecording,
  dimmed,
  onSelect,
  onRename,
}: {
  phase: LivePhase;
  selected: boolean;
  completed: boolean;
  reRecording: boolean;
  dimmed: boolean;
  onSelect: () => void;
  onRename: (title: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(phase.title);
  useEffect(() => setDraft(phase.title), [phase.title]);

  const thumb = phase.thumbs[phase.thumbs.length - 1];
  const tone = reRecording
    ? "re-recording"
    : completed
      ? "completed"
      : "default";

  return (
    <li
      className="sp__card"
      data-selected={selected || undefined}
      data-tone={tone}
      data-dim={dimmed || undefined}
    >
      <button
        type="button"
        className="sp__cardSummary"
        onClick={onSelect}
        aria-pressed={selected}
      >
        <span className="sp__index">{phase.index}</span>

        {/* Evidence Thumbnail 33:57 — 64x44 with a 48x28 window at (7,7). The
            window is the empty state; a real capture replaces it. */}
        <span className="sp__thumb">
          {thumb ? (
            <img src={thumb} alt="" />
          ) : (
            <span className="sp__thumbWindow" aria-hidden="true" />
          )}
          {/* Saved redaction mask 150:1411 — opaque, because it stands for what
              was burned into the file rather than for a preview. */}
          {phase.redacted && (
            <span className="sp__thumbMask" aria-hidden="true" />
          )}
        </span>

        <span className="sp__copy">
          {editing ? (
            <input
              className="sp__rename"
              autoFocus
              value={draft}
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={() => {
                setEditing(false);
                if (draft.trim() && draft !== phase.title)
                  onRename(draft.trim());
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
            <span className="sp__cardTitle">{phase.title}</span>
          )}
          <span className="sp__cardMeta">
            {fmt(phase.durationMs)} · {plural(phase.captureCount, "image")}
          </span>
        </span>
        {/* Redacted evidence label 150:1412 — the mask is a black rectangle and
            nothing else; the word is what says it was deliberate. */}
        {phase.redacted && <span className="sp__redacted">Redacted</span>}
      </button>

      {/* Actions 33:71 — only the Selected variant exposes them, and 149:1009
          shows the re-recording card with none: the countdown belongs to the
          overlay scrim, and the footer is what ends the re-record. */}
      {selected && (
        <div className="sp__actions">
          <button
            type="button"
            className="sp__act"
            onClick={() => setEditing(true)}
          >
            Edit
          </button>
        </div>
      )}
    </li>
  );
}
