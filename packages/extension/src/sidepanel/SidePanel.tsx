import { useEffect, useMemo, useRef, useState } from "react";

import {
  Button,
  EvidenceThumbnail,
  Icon,
  MAX_TASK_DESCRIPTION_LENGTH,
  StatusPill,
  TextAreaField,
  type CaptureMarker,
  type ExtensionMessage,
  type LivePhase,
  type RecorderState,
  type SendState,
} from "@teachonce/shared";

import {
  DASHBOARD_URL,
  NOTICE_STORAGE_KEY,
  SAVED_SESSION_ID_KEY,
  SEND_STATE_STORAGE_KEY,
  STATE_STORAGE_KEY,
  STEPS_HINT_STORAGE_KEY,
} from "../config";
import { openReviewLayer } from "../layer/controller";
import { IDLE_SEND_STATE } from "../sendFlow";
import { assignSteps, moveCaptures } from "./reviewSteps";
import { useReview } from "./useReview";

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

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function SidePanel() {
  const [state, setState] = useState<RecorderState>(IDLE);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [persistedSendState, setPersistedSendState] =
    useState<SendState>(IDLE_SEND_STATE);
  const [, setTick] = useState(0);
  const [editShots, setEditShots] = useState(false);
  const [tickedIds, setTickedIds] = useState<ReadonlySet<string>>(() => new Set());
  const [moveNote, setMoveNote] = useState("");
  const [hintOpen, setHintOpen] = useState(false);
  const editToggleRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    void chrome.storage.local
      .get(STEPS_HINT_STORAGE_KEY)
      .then((v) => setHintOpen(!v[STEPS_HINT_STORAGE_KEY]));
  }, []);

  useEffect(() => {
    setEditShots(false);
    setTickedIds(new Set());
    setMoveNote("");
  }, [sessionId]);

  useEffect(() => {
    void chrome.storage.local
      .get([
        STATE_STORAGE_KEY,
        SAVED_SESSION_ID_KEY,
        NOTICE_STORAGE_KEY,
        SEND_STATE_STORAGE_KEY,
      ])
      .then((v) => {
        setState((v[STATE_STORAGE_KEY] as RecorderState) ?? IDLE);
        setSessionId((v[SAVED_SESSION_ID_KEY] as string | undefined) ?? null);
        setNotice((v[NOTICE_STORAGE_KEY] as string) ?? null);
        setPersistedSendState(
          (v[SEND_STATE_STORAGE_KEY] as SendState | undefined) ?? IDLE_SEND_STATE,
        );
      });

    const onChange = (
      changes: Record<string, chrome.storage.StorageChange>,
      area: string,
    ) => {
      if (area !== "local") return;
      if (changes[STATE_STORAGE_KEY]) {
        setState((changes[STATE_STORAGE_KEY].newValue as RecorderState) ?? IDLE);
      }
      if (changes[SAVED_SESSION_ID_KEY]) {
        const nextId =
          (changes[SAVED_SESSION_ID_KEY].newValue as string | undefined) ?? null;
        setSessionId(nextId);
        setConfirmOpen(false);
      }
      if (changes[NOTICE_STORAGE_KEY]) {
        setNotice((changes[NOTICE_STORAGE_KEY].newValue as string) ?? null);
      }
      if (changes[SEND_STATE_STORAGE_KEY]) {
        setPersistedSendState(
          (changes[SEND_STATE_STORAGE_KEY].newValue as SendState | undefined) ??
            IDLE_SEND_STATE,
        );
      }
    };

    chrome.storage.onChanged.addListener(onChange);
    return () => chrome.storage.onChanged.removeListener(onChange);
  }, []);

  const recording = state.status !== "idle";
  const counting = state.status === "countdown";

  // Review hook is enabled only when NOT recording/counting so nothing from older sessions is shown while recording.
  const reviewEnabled = !recording && !counting && Boolean(sessionId);
  const review = useReview(reviewEnabled ? sessionId : null, reviewEnabled);

  const nothingToMove =
    (review.session?.phases.length ?? 0) < 2 || review.keptCaptures.length === 0;
  useEffect(() => {
    if (!nothingToMove) return;
    setEditShots(false);
    setTickedIds(new Set());
  }, [nothingToMove]);

  useEffect(() => {
    if (!recording) return;
    const id = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(id);
  }, [recording]);

  useEffect(() => {
    setSelectedId((cur) => {
      if (cur && state.phases.some((p) => p.id === cur)) return cur;
      const live = state.status !== "idle";
      return (live ? state.activePhaseId : null) ?? state.phases[0]?.id ?? null;
    });
  }, [state.phases, state.activePhaseId, state.status]);

  // Collapse confirmation block when transitioning into recording, sent, failed, or discarded.
  useEffect(() => {
    if (recording || review.isSent || review.isFailed || review.discarded) {
      setConfirmOpen(false);
    }
  }, [recording, review.isSent, review.isFailed, review.discarded]);

  const totalLiveMs = useMemo(() => {
    if (recording && state.startedAt) return Date.now() - state.startedAt;
    return state.phases.reduce((a, p) => a + p.durationMs, 0);
  }, [recording, state.startedAt, state.phases]);

  const totalLiveCaptures = state.phases.reduce((a, p) => a + p.captureCount, 0);

  async function start() {
    setError(null);
    setBusy(true);
    setConfirmOpen(false);
    const res = await send({
      type: "TEACHONCE_START",
      workflowName: name || undefined,
    });
    setBusy(false);
    if (!res.ok) setError(res.error ?? "Could not start recording.");
  }

  /* ---------- Live recording & countdown states (kept clean, nothing from older sessions) ---------- */
  if (recording) {
    const rePhase = state.phases.find((p) => p.id === state.activePhaseId);
    const title = counting
      ? `Re-recording Step ${rePhase?.index ?? 1}`
      : "Recording your task";
    const description = counting
      ? "Repeat only this step. Earlier and later steps stay unchanged."
      : "Steps appear here as you work. Stop when the task is finished.";

    return (
      <div className="sp">
        <Header phaseCount={state.phases.length} title={title} description={description} />

        <div className="sp__body">
          {error && (
            <p className="sp__error">
              <Icon name="info" size={13} /> {error}
            </p>
          )}
          <ul className="sp__list">
            {state.phases.map((p) => {
              const isReRecording = counting && p.id === state.activePhaseId;
              return (
                <LivePhaseCard
                  key={p.id}
                  phase={p}
                  selected={!counting && p.id === selectedId}
                  reRecording={isReRecording}
                  dimmed={counting && !isReRecording}
                  onSelect={() => setSelectedId(p.id)}
                  onRename={(t) =>
                    void send({ type: "TEACHONCE_RENAME_PHASE", id: p.id, title: t })
                  }
                />
              );
            })}
          </ul>
        </div>

        <footer className="sp__foot">
          <div className="sp__summary">
            <span className="sp__summaryLeft">
              {plural(state.phases.length, "step")} ·{" "}
              {plural(totalLiveCaptures, "screenshot")} · {fmt(totalLiveMs)}
            </span>
            <span className="sp__status" data-tone="neutral">
              Recording
            </span>
          </div>
          <button
            className="sp__send"
            onClick={() => void send({ type: "TEACHONCE_STOP" })}
          >
            {counting ? "Finish re-recording" : "Stop recording"}
          </button>
        </footer>
      </div>
    );
  }

  /* ---------- Sent state (also reachable after clearSessionsAfterUpload removes SAVED_SESSION_ID_KEY) ---------- */
  const showSentScreen =
    review.isSent || (!sessionId && persistedSendState.phase === "sent");
  if (showSentScreen) {
    const handoffUrl =
      review.sentSnapshot?.handoffUrl ??
      (review.sendState.phase === "sent"
        ? review.sendState.handoffUrl
        : persistedSendState.phase === "sent"
          ? persistedSendState.handoffUrl
          : `${DASHBOARD_URL.replace(/\/+$/, "")}/library`);
    const sentDisplayName =
      review.workflowName.trim() || review.session?.workflowName || "Your task";
    const sentPhaseCount = review.session?.phases.length ?? 0;

    const handleRecordNewTask = () => {
      setPersistedSendState(IDLE_SEND_STATE);
      setSessionId(null);
      setName("");
      setError(null);
      void chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE });
    };

    return (
      <div className="sp">
        <Header
          phaseCount={sentPhaseCount}
          title="Workflow ready"
          description="Your recording was sent to TeachOnce. The copy in this browser was deleted."
        />
        <div className="sp__body">
          <div className="sp__sentCard">
            <StatusPill tone="success">Sent</StatusPill>
            <p className="sp__sentTitle">{sentDisplayName}</p>
            <p className="sp__note">
              {sentPhaseCount > 0
                ? `${plural(sentPhaseCount, "step")} sent · Ready to test in TeachOnce.`
                : "Ready to test in TeachOnce."}
            </p>
          </div>
        </div>
        <footer className="sp__foot">
          <Button
            variant="primary"
            onClick={() => void chrome.tabs.create({ url: handoffUrl })}
          >
            Open workflow library
          </Button>
          <Button variant="secondary" onClick={handleRecordNewTask}>
            Record another task
          </Button>
        </footer>
      </div>
    );
  }

  /* ---------- Start screen (no saved recording or discarded) ---------- */
  if (!sessionId || review.discarded || (review.loadStatus === "empty" && !review.cleanError)) {
    return (
      <div className="sp">
        <Header
          phaseCount={0}
          title="Record a task"
          description="Name the task, then start. A toolbar appears at the top of the page and every marker lands here as a step."
        />

        <div className="sp__body sp__body--form">
          {review.discarded && (
            <div className="sp__banner" data-tone="success" role="status">
              <Icon name="check" size={13} />
              <span>Recording deleted. Nothing was sent.</span>
            </div>
          )}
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
            Passwords are never captured. Sensitive fields are masked before anything is stored.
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

  /* ---------- Loading saved recording ---------- */
  if (review.loadStatus === "loading" || (!review.session && !review.cleanError)) {
    return (
      <div className="sp">
        <Header
          phaseCount={state.phases.length}
          title="Loading recording…"
          description="Nothing has been sent yet."
        />
        <div className="sp__body">
          <p className="sp__note" role="status">
            Loading your steps and screenshots…
          </p>
        </div>
      </div>
    );
  }

  /* ---------- Error loading recording ---------- */
  if (!review.session) {
    return (
      <div className="sp">
        <Header
          phaseCount={0}
          title="Nothing to review"
          description={review.cleanError ?? "No matching recording was found in this browser."}
        />
        <div className="sp__body">
          <Button variant="primary" onClick={review.openLibrary}>
            Open workflow library
          </Button>
        </div>
      </div>
    );
  }

  const session = review.session;

  /* A removed screenshot may still be in the set. */
  const ticked = review.keptCaptures.filter((c) => tickedIds.has(c.id)).map((c) => c.id);
  const canMove = session.phases.length > 1 && review.keptCaptures.length > 0;
  const editing = editShots && canMove;

  const setEditMode = (on: boolean) => {
    setEditShots(on);
    setTickedIds(new Set());
    setMoveNote("");
  };

  const leaveEditMode = () => {
    setEditMode(false);
    editToggleRef.current?.focus();
  };

  const moveShots = (ids: string[], target: number) => {
    const next = moveCaptures(session.phases, review.keptCaptures, ids, target);
    if (next === session.phases) return;
    const changed = assignSteps(review.keptCaptures, next).filter(
      (c, i) => c.phaseId !== review.keptCaptures[i].phaseId,
    );
    const along = changed.filter((c) => !ids.includes(c.id)).length;
    setMoveNote(
      `Moved ${plural(changed.length, "screenshot")} to step ${target + 1}.` +
        (along > 0 ? ` ${along} came along to keep the order.` : ""),
    );
    setTickedIds(new Set());
    review.handleMoveCaptures(ids, target);
  };

  /* ---------- Control centre: review, redact, confirm & send ---------- */
  const hosts = review.keptHosts ?? state.hosts ?? [];
  const hasOtherLabels = review.labelsByPhase.otherLabels.length > 0;
  const statusTone = review.isFailed
    ? "bad"
    : review.isBusy
      ? "neutral"
      : "good";
  const statusText = review.cleaning
    ? "Preparing…"
    : review.sendState.phase === "sending"
      ? "Sending…"
      : review.isFailed
        ? "Send failed"
        : "Not sent";

  return (
    <div className="sp">
      <Header
        phaseCount={session.phases.length}
        title="Check before sending"
        description="Nothing has been sent yet. Click any screenshot to hide private details over the page."
      />

      <div className="sp__body sp__body--review">
        {notice && (
          <p className="sp__error" role="status">
            <Icon name="info" size={13} /> {notice}
          </p>
        )}

        {error && (
          <p className="sp__error" role="alert">
            <Icon name="info" size={13} /> {error}
          </p>
        )}

        <section className="sp__reviewSection" aria-label="Task details">
          <label htmlFor="review-workflow-name" className="sp__label">
            Task name
          </label>
          <input
            id="review-workflow-name"
            className="sp__input"
            type="text"
            placeholder="Name this task"
            value={review.workflowName}
            onChange={(e) => review.setWorkflowName(e.target.value)}
            disabled={review.isBusy}
          />
          <TextAreaField
            label="What should TeachOnce automate?"
            hint="Optional note sent with your recording."
            placeholder="e.g. Copy new invoice emails into the monthly tracking sheet."
            value={review.taskDescription}
            maxLength={MAX_TASK_DESCRIPTION_LENGTH}
            onChange={(e) => review.setTaskDescription(e.target.value)}
            disabled={review.isBusy}
          />
        </section>

        <div className="sp__countsRow">
          <span>
            {plural(session.phases.length, "step")} ·{" "}
            {plural(review.keptCaptures.length, "screenshot")}
            {review.totalMasks > 0
              ? ` · ${plural(review.totalMasks, "redaction")}`
              : ""}
          </span>
          {hosts.length > 0 && (
            <span className="sp__sites" data-testid="included-sites">
              Sites: {hosts.join(", ")}
            </span>
          )}
        </div>

        {review.keptCaptures.length === 0 && (
          <div className="sp__banner" data-tone="neutral" role="status">
            <Icon name="info" size={13} />
            <span>
              No screenshots in this recording. You can still send your steps
              and note, or delete the recording.
            </span>
          </div>
        )}

        {hintOpen && (
          <div className="sp__banner" data-tone="neutral" role="note">
            <Icon name="info" size={13} />
            <span>
              + adds a step and − deletes one. Drag screenshots between steps,
              or tick several with the pencil. What you did around them moves
              along.
            </span>
            <button
              type="button"
              className="sp__act"
              onClick={() => {
                setHintOpen(false);
                void chrome.storage.local.set({ [STEPS_HINT_STORAGE_KEY]: true });
              }}
            >
              Got it
            </button>
          </div>
        )}

        {canMove && (
          <div
            className="sp__moveBar"
            data-editing={editing || undefined}
            onKeyDown={(e) => {
              if (editing && e.key === "Escape") leaveEditMode();
            }}
          >
            {editing && (
              <>
                <span className="sp__moveCount">{ticked.length} selected</span>
                <select
                  className="sp__moveSelect"
                  aria-label="Move selected screenshots to a step"
                  disabled={review.isBusy || ticked.length === 0}
                  value=""
                  onChange={(e) => moveShots(ticked, Number(e.target.value))}
                >
                  <option value="" disabled>
                    Move to…
                  </option>
                  {session.phases.map((phase, i) => (
                    <option key={phase.id} value={i}>
                      Step {i + 1}
                    </option>
                  ))}
                </select>
              </>
            )}
            <button
              ref={editToggleRef}
              type="button"
              className="sp__iconBtn"
              aria-label="Select screenshots to move"
              aria-pressed={editing}
              title={editing ? "Done selecting" : "Select screenshots to move"}
              disabled={review.isBusy}
              onClick={() => setEditMode(!editing)}
            >
              <Icon name={editing ? "check" : "pencil"} size={14} />
            </button>
          </div>
        )}

        <p className="sp__note sp__moveNote" role="status">
          {moveNote}
        </p>

        <ol
          className="sp__list"
          onKeyDown={(e) => {
            if (editing && e.key === "Escape") leaveEditMode();
          }}
        >
          {review.phaseGroups.map(({ phase, index, captures }) => {
            const stepLabels = review.labelsByPhase.byPhaseId[phase.id] ?? [];
            return (
              <ReviewStepCard
                key={phase.id}
                phaseId={phase.id}
                index={index}
                title={phase.title}
                captures={captures}
                redactions={review.redactions}
                labels={stepLabels}
                busy={review.isBusy}
                stepCount={session.phases.length}
                onMoveCaptures={moveShots}
                editShots={editing}
                ticked={ticked}
                onTick={(captureId) =>
                  setTickedIds((prev) => {
                    const next = new Set(prev);
                    if (!next.delete(captureId)) next.add(captureId);
                    return next;
                  })
                }
                onAddStep={() => review.handleAddStep(index - 1)}
                hasContent={review.stepsWithContent.has(index - 1)}
                onRemoveStep={() => review.handleRemoveStep(index - 1)}
                onDeleteContents={() => review.handleDeleteStepContents(index - 1)}
                onRename={(t) => void review.renamePhase(phase.id, t)}
                onOpenCapture={(captureId) => {
                  setError(null);
                  void openReviewLayer(session.id, captureId).catch((e: unknown) => {
                    setError(
                      e instanceof Error
                        ? e.message
                        : "Could not open screenshot editor.",
                    );
                  });
                }}
                onRemoveCapture={review.handleRemoveCapture}
                onRemoveLabel={review.handleRemoveLabel}
              />
            );
          })}
        </ol>

        {hasOtherLabels && (
          <section className="sp__otherLabels" aria-label="Other button names">
            <h3 className="sp__labelsTitle">Other button names</h3>
            <p className="sp__labelsNote">
              Removing a name applies to the whole recording.
            </p>
            <ul className="sp__labelChips">
              {review.labelsByPhase.otherLabels.map((label) => (
                <li key={label} className="sp__chip">
                  <span className="sp__chipText">{label}</span>
                  <button
                    type="button"
                    className="sp__chipRemove"
                    aria-label={`Remove ${label}`}
                    disabled={review.isBusy}
                    onClick={() => review.handleRemoveLabel(label)}
                  >
                    ×
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}

        {review.cleanError && (
          <div className="sp__banner" data-tone="error" role="alert">
            <Icon name="info" size={13} />
            <span>{review.cleanError}</span>
          </div>
        )}

        {review.isFailed && review.sendState.phase === "failed" && (
          <div className="sp__banner" data-tone="error" role="alert">
            <Icon name="info" size={13} />
            <span>
              <strong>Could not send.</strong> {review.sendState.error}
            </span>
          </div>
        )}

        {review.downloadError && (
          <div className="sp__banner" data-tone="error" role="alert">
            <Icon name="info" size={13} />
            <span>{review.downloadError}</span>
          </div>
        )}

        {review.downloadMessage && (
          <div className="sp__banner" data-tone="success" role="status">
            <Icon name="check" size={13} />
            <span>{review.downloadMessage}</span>
          </div>
        )}

        {confirmOpen && (
          <section className="sp__confirm" aria-label="Confirm before sending">
            <h3 className="sp__confirmTitle">Ready to send?</h3>
            <p className="sp__confirmText">
              Sent: {plural(session.phases.length, "step")},{" "}
              {plural(review.keptCaptures.length, "screenshot")} (with your
              redactions burned in), what you clicked and typed into (not what
              you typed), website addresses, your task name, note and picture descriptions. Text on
              pages is removed, but screenshots can still show what is not
              covered by a box.
            </p>
            <p className="sp__consent">
              TeachOnce and its AI will receive the cleaned recording.
            </p>
            <div className="sp__confirmActions">
              <Button
                variant="secondary"
                disabled={review.isBusy}
                onClick={() => setConfirmOpen(false)}
              >
                Back
              </Button>
              <Button
                variant="primary"
                disabled={review.isBusy}
                onClick={() => void review.cleanAndSend()}
              >
                {review.cleaning
                  ? "Preparing…"
                  : review.sendState.phase === "sending"
                    ? "Sending…"
                    : review.isFailed
                      ? "Try again"
                      : "Send to TeachOnce"}
              </Button>
            </div>
          </section>
        )}
      </div>

      <footer className="sp__foot">
        <div className="sp__summary">
          <button
            type="button"
            className="sp__deleteLink"
            disabled={review.isBusy}
            onClick={() => void review.handleDiscard()}
          >
            Delete recording
          </button>
          <span className="sp__status" data-tone={statusTone}>
            {statusTone === "bad" && <Icon name="info" size={12} />}
            {statusText}
          </span>
        </div>

        {review.sendState.phase === "sending" && (
          <div className="sp__progress" role="progressbar" aria-label="Sending">
            <span className="sp__progressBar" />
          </div>
        )}

        {review.isFailed && (
          <div className="sp__failedActions">
            <Button
              variant="secondary"
              disabled={review.isBusy}
              onClick={() => void review.handleDownloadCleaned()}
            >
              Download file
            </Button>
            <Button
              variant="primary"
              disabled={review.isBusy}
              onClick={() => void review.cleanAndSend()}
            >
              Try again
            </Button>
          </div>
        )}

        {!review.isFailed && !confirmOpen && (
          <button
            type="button"
            className="sp__send"
            data-busy={review.isBusy || undefined}
            disabled={review.isBusy}
            onClick={() => setConfirmOpen(true)}
          >
            {review.cleaning
              ? "Preparing…"
              : review.sendState.phase === "sending"
                ? "Sending…"
                : "Review & send"}
          </button>
        )}
      </footer>
    </div>
  );
}

function Header({
  phaseCount,
  title,
  description,
}: {
  phaseCount: number;
  title: string;
  description: string;
}) {
  return (
    <header className="sp__head">
      <div className="sp__brandRow">
        <span className="sp__brand">TeachOnce</span>
        {phaseCount > 0 && (
          <span className="sp__count">{plural(phaseCount, "step")}</span>
        )}
      </div>
      <h1 className="sp__title">{title}</h1>
      <p className="sp__desc">{description}</p>
    </header>
  );
}

function LivePhaseCard({
  phase,
  selected,
  reRecording,
  dimmed,
  onSelect,
  onRename,
}: {
  phase: LivePhase;
  selected: boolean;
  reRecording: boolean;
  dimmed: boolean;
  onSelect: () => void;
  onRename: (title: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(phase.title);
  useEffect(() => setDraft(phase.title), [phase.title]);

  return (
    <li
      className="sp__card"
      data-selected={selected || undefined}
      data-tone={reRecording ? "re-recording" : "default"}
      data-dim={dimmed || undefined}
    >
      <button
        type="button"
        className="sp__cardSummary"
        onClick={onSelect}
        aria-pressed={selected}
      >
        <span className="sp__index">{phase.index}</span>
        <span className="sp__thumb">
          <span className="sp__thumbWindow" aria-hidden="true" />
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
            <span className="sp__cardTitle">{phase.title}</span>
          )}
          <span className="sp__cardMeta">
            {fmt(phase.durationMs)} · {plural(phase.captureCount, "screenshot")}
          </span>
        </span>
      </button>

      {selected && (
        <div className="sp__actions">
          <button
            type="button"
            className="sp__act"
            onClick={() => setEditing(true)}
          >
            Rename
          </button>
        </div>
      )}
    </li>
  );
}

const CAPTURE_DRAG = "text/x-teachonce-capture";

function ReviewStepCard({
  phaseId,
  index,
  title,
  captures,
  redactions,
  labels,
  busy,
  stepCount,
  onMoveCaptures,
  editShots,
  ticked,
  onTick,
  onAddStep,
  hasContent,
  onRemoveStep,
  onDeleteContents,
  onRename,
  onOpenCapture,
  onRemoveCapture,
  onRemoveLabel,
}: {
  phaseId: string;
  index: number;
  title: string;
  captures: CaptureMarker[];
  redactions: Record<string, { id: string; x: number; y: number; w: number; h: number }[]>;
  labels: string[];
  busy: boolean;
  stepCount: number;
  onMoveCaptures: (captureIds: string[], targetStep: number) => void;
  editShots: boolean;
  ticked: string[];
  onTick: (captureId: string) => void;
  onAddStep: () => void;
  hasContent: boolean;
  onRemoveStep: () => void;
  onDeleteContents: () => void;
  onRename: (title: string) => void;
  onOpenCapture: (captureId: string) => void;
  onRemoveCapture: (captureId: string) => void;
  onRemoveLabel: (label: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(title);
  useEffect(() => setDraft(title), [title]);
  const [over, setOver] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const neighbour = index === 1 ? 2 : index - 1;

  return (
    <li
      className="sp__card sp__reviewCard"
      data-phase-id={phaseId}
      data-over={over || undefined}
      onDragOver={(e) => {
        if (busy || !e.dataTransfer.types.includes(CAPTURE_DRAG)) return;
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOver(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        const data = e.dataTransfer.getData(CAPTURE_DRAG);
        if (data && !busy) onMoveCaptures(data.split("\n"), index - 1);
      }}
    >
      <div className="sp__reviewStepHead">
        <span className="sp__index">{index}</span>
        <div className="sp__copy">
          {editing ? (
            <input
              className="sp__rename"
              aria-label={`Rename step ${index}`}
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={() => {
                setEditing(false);
                if (draft.trim() && draft.trim() !== title) {
                  onRename(draft.trim());
                }
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter") (e.target as HTMLInputElement).blur();
                if (e.key === "Escape") {
                  e.stopPropagation();
                  setDraft(title);
                  setEditing(false);
                }
              }}
            />
          ) : (
            <span className="sp__cardTitle">{title}</span>
          )}
          <span className="sp__cardMeta">{plural(captures.length, "screenshot")}</span>
        </div>
        <button
          type="button"
          className="sp__act"
          disabled={busy}
          onClick={() => setEditing(true)}
        >
          Rename
        </button>
        <button
          type="button"
          className="sp__iconBtn"
          aria-label={`Add a step below step ${index}`}
          title="Add a step below"
          disabled={busy}
          onClick={onAddStep}
        >
          <Icon name="plus" size={14} />
        </button>
        {stepCount > 1 && (
          <button
            type="button"
            className="sp__iconBtn"
            aria-label={`Delete step ${index}`}
            aria-expanded={hasContent ? deleting : undefined}
            title="Delete this step"
            disabled={busy}
            onClick={() => (hasContent ? setDeleting(!deleting) : onRemoveStep())}
          >
            <Icon name="minus" size={14} />
          </button>
        )}
      </div>

      {deleting && stepCount > 1 && (
        <div className="sp__stepTools" role="group" aria-label={`Delete step ${index}`}>
          <button
            type="button"
            className="sp__act"
            disabled={busy}
            onClick={() => {
              setDeleting(false);
              onRemoveStep();
            }}
          >
            Keep contents (join step {neighbour})
          </button>
          <button
            type="button"
            className="sp__act"
            disabled={busy}
            onClick={() => {
              const sure = window.confirm(
                `Delete step ${index} with its screenshots, clicks and typing? None of it will be sent. This cannot be undone.`,
              );
              if (!sure) return;
              setDeleting(false);
              onDeleteContents();
            }}
          >
            Delete everything
          </button>
          <button type="button" className="sp__act" onClick={() => setDeleting(false)}>
            Cancel
          </button>
        </div>
      )}

      {captures.length > 0 && (
        <div className="sp__thumbGrid" data-testid={`step-grid-${index}`}>
          {captures.map((cap, ci) => {
            const capRegions = (redactions[cap.id] ?? []).filter(
              (r) => r.w > 0 && r.h > 0,
            );
            const maskCount = capRegions.length;
            return (
              <div
                key={cap.id}
                className="sp__gridItem"
                data-ticked={(editShots && ticked.includes(cap.id)) || undefined}
                draggable={!busy}
                onDragStart={(e) => {
                  /* Dragging a ticked screenshot takes all the ticked ones. */
                  const ids = editShots && ticked.includes(cap.id) ? ticked : [cap.id];
                  e.dataTransfer.setData(CAPTURE_DRAG, ids.join("\n"));
                }}
              >
                <div className="sp__gridFrame">
                  {editShots && (
                    <input
                      type="checkbox"
                      className="sp__gridTick"
                      aria-label={`Select screenshot ${ci + 1} of step ${index}`}
                      disabled={busy}
                      checked={ticked.includes(cap.id)}
                      onChange={() => onTick(cap.id)}
                    />
                  )}
                  <EvidenceThumbnail
                    src={cap.thumb}
                    redacted={maskCount > 0}
                    regions={capRegions}
                    label={`Step ${index} · ${title}, screenshot ${ci + 1}${
                      maskCount > 0 ? ` (${plural(maskCount, "redaction")})` : ""
                    }`}
                    onClick={() => {
                      if (!busy) onOpenCapture(cap.id);
                    }}
                  />
                </div>
                <div className="sp__gridMeta">
                  <span className="sp__gridCaption">
                    #{ci + 1}
                    {maskCount > 0 ? ` · ${maskCount} box${maskCount === 1 ? "" : "es"}` : ""}
                  </span>
                  <button
                    type="button"
                    className="sp__gridRemove"
                    aria-label={`Remove screenshot ${ci + 1} from step ${index}`}
                    disabled={busy}
                    onClick={() => onRemoveCapture(cap.id)}
                  >
                    Remove
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {labels.length > 0 && (
        <div className="sp__stepLabels">
          <p className="sp__labelsTitle">
            Button names that will be sent from this step
          </p>
          <p className="sp__labelsNote">
            Removing a name applies to the whole recording.
          </p>
          <ul className="sp__labelChips">
            {labels.map((label) => (
              <li key={label} className="sp__chip">
                <span className="sp__chipText">{label}</span>
                <button
                  type="button"
                  className="sp__chipRemove"
                  aria-label={`Remove ${label}`}
                  disabled={busy}
                  onClick={() => onRemoveLabel(label)}
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}
