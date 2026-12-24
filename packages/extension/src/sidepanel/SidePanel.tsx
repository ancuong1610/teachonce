import {
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent,
  type ReactNode,
} from "react";

import {
  Button,
  EvidenceThumbnail,
  Icon,
  MAX_TASK_DESCRIPTION_LENGTH,
  TextAreaField,
  type CaptureMarker,
  type ExtensionMessage,
  type RecorderState,
  type SendState,
} from "@teachonce/shared";

import {
  NOTICE_STORAGE_KEY,
  SAVED_SESSION_ID_KEY,
  SEND_STATE_STORAGE_KEY,
  STATE_STORAGE_KEY,
} from "../config";
import { openReviewLayer } from "../layer/controller";
import { IDLE_SEND_STATE } from "../sendFlow";
import { TourContext } from "./Tour";
import { showLibrary } from "./showLibrary";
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
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [persistedSendState, setPersistedSendState] =
    useState<SendState>(IDLE_SEND_STATE);
  const [, setTick] = useState(0);
  const [moveNote, setMoveNote] = useState("");
  const confirmRef = useRef<HTMLElement>(null);

  /* The confirmation opens at the end of a long list; bring it into view. */
  useEffect(() => {
    if (confirmOpen) confirmRef.current?.scrollIntoView({ block: "nearest" });
  }, [confirmOpen]);

  useEffect(() => setMoveNote(""), [sessionId]);

  /* The next recording starts with an empty name. */
  useEffect(() => {
    if (persistedSendState.phase === "sent") setName("");
  }, [persistedSendState.phase]);

  /* The library tab takes over once a recording is sent, so the panel closes.
     Not when this page is an ordinary tab, or the library did not open. */
  const wasSending = useRef(false);
  useEffect(() => {
    const { phase } = persistedSendState;
    if (phase === "sending") wasSending.current = true;
    if (phase !== "sent" || !wasSending.current) return;
    wasSending.current = false;
    if (persistedSendState.libraryNotOpened) return;
    void chrome.tabs?.getCurrent?.().then((tab) => {
      if (!tab) window.close();
    });
  }, [persistedSendState]);

  /* A picture moved by keyboard keeps the focus in its new step. */
  const [focusShot, setFocusShot] = useState<string | null>(null);
  useEffect(() => {
    if (!focusShot) return;
    document
      .querySelector<HTMLElement>(`[data-capture="${CSS.escape(focusShot)}"] button`)
      ?.focus();
    setFocusShot(null);
  });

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

  useEffect(() => {
    if (!recording) return;
    const id = window.setInterval(() => setTick((t) => t + 1), 1000);
    return () => window.clearInterval(id);
  }, [recording]);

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
    /* Clears the "Sent" note left by the previous recording. */
    setPersistedSendState(IDLE_SEND_STATE);
    void chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: IDLE_SEND_STATE });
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
      ? "Do only this step again. The other steps stay as they are."
      : "Do the task as you normally would. Your steps show up here.";

    return (
      <div className="sp">
        <Header phaseCount={state.phases.length} title={title} description={description} />

        <div className="sp__body">
          {error && (
            <p className="sp__error">
              <Icon name="info" size={13} /> {error}
            </p>
          )}
          {!counting && (
            <Hint label="How recording works">
              Moving on to the next part? Press <strong>New step</strong> in the toolbar on
              the page. Press <strong>Stop</strong> when you have finished.
            </Hint>
          )}
          <ol className="sp__list">
            {state.phases.map((p) => {
              const isReRecording = counting && p.id === state.activePhaseId;
              return (
                <li
                  key={p.id}
                  className="sp__step"
                  data-tone={isReRecording ? "re-recording" : undefined}
                  data-dim={(counting && !isReRecording) || undefined}
                >
                  <span className="sp__index">{p.index}</span>
                  <div className="sp__card">
                    <StepTitle
                      index={p.index}
                      title={p.title}
                      onRename={(t) =>
                        void send({ type: "TEACHONCE_RENAME_PHASE", id: p.id, title: t })
                      }
                    />
                    <span className="sp__cardMeta">
                      {fmt(p.durationMs)} · {plural(p.captureCount, "screenshot")}
                    </span>
                  </div>
                </li>
              );
            })}
          </ol>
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

  /* After sending, the workflow library has already opened; the panel starts over. */
  const justSent =
    review.isSent || (!sessionId && persistedSendState.phase === "sent");

  /* ---------- Start screen (no saved recording or discarded) ---------- */
  const openSentLibrary = () => {
    const sent = persistedSendState.phase === "sent" ? persistedSendState : null;
    if (!sent?.libraryNotOpened) {
      void showLibrary();
      return;
    }
    const { libraryNotOpened: _, ...opened } = sent;
    void showLibrary(sent.handoffUrl).then(() =>
      chrome.storage.local.set({ [SEND_STATE_STORAGE_KEY]: opened }),
    );
  };

  if (
    justSent ||
    !sessionId ||
    review.discarded ||
    (review.loadStatus === "empty" && !review.cleanError)
  ) {
    return (
      <div className="sp">
        <Header
          phaseCount={0}
          title="Record a task"
          description="Do the task once while TeachOnce watches. It learns the steps from you."
        />

        <div className="sp__body sp__body--form">
          {justSent && (
            <div className="sp__banner" data-tone="success" role="status">
              <Icon name="check" size={13} />
              <span>
                Sent. Follow the progress in your{" "}
                <button type="button" className="sp__bannerLink" onClick={openSentLibrary}>
                  workflow library
                </button>
                .
              </span>
            </div>
          )}
          {review.discarded && (
            <div className="sp__banner" data-tone="success" role="status">
              <Icon name="check" size={13} />
              <span>Recording deleted. Nothing was sent.</span>
            </div>
          )}
          <label className="sp__label" htmlFor="wf">
            Workflow name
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
          <h2 className="sp__sectionTitle">How it works</h2>
          <ol className="sp__how">
            <li>Press <strong>Start recording</strong>. A toolbar appears on the page.</li>
            <li>Do your task. Press <strong>New step</strong> when you move to the next part.</li>
            <li>Press <strong>Stop</strong>, check what was recorded, then send it.</li>
          </ol>
          <p className="sp__note sp__privacy">
            <Icon name="lock" size={14} />
            <span>
              Passwords are never captured. Sensitive fields are masked before anything is
              stored.
            </span>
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
          <Button variant="primary" onClick={() => void showLibrary()}>
            Open workflow library
          </Button>
        </div>
      </div>
    );
  }

  const session = review.session;

  const moveShot = (captureId: string, target: number) => {
    const shot = review.keptCaptures.find((c) => c.id === captureId);
    if (!shot || !session.phases[target] || shot.phaseId === session.phases[target].id) return;
    setMoveNote(`Moved the screenshot to step ${target + 1}.`);
    review.handleMoveCapture(captureId, target);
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
        description="Nothing has been sent yet. Name it, check the steps, then send."
      />

      <div className="sp__body sp__body--review" onDragOver={scrollWhileDragging}>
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
            Workflow name
          </label>
          <div className="sp__nameField">
            <input
              id="review-workflow-name"
              className="sp__input sp__input--name"
              type="text"
              placeholder="Name this workflow"
              value={review.workflowName}
              onChange={(e) => review.setWorkflowName(e.target.value)}
              disabled={review.isBusy}
            />
            <Icon name="pencil" size={15} />
          </div>
          {["", "Untitled task"].includes(review.workflowName.trim()) && (
            <p className="sp__note sp__nameHint">Give it a name you will recognise later.</p>
          )}
          <TextAreaField
            label="What should TeachOnce do for you?"
            hint="Optional note sent with your recording."
            placeholder="e.g. Copy new invoice emails into the monthly tracking sheet."
            value={review.taskDescription}
            maxLength={MAX_TASK_DESCRIPTION_LENGTH}
            onChange={(e) => review.setTaskDescription(e.target.value)}
            disabled={review.isBusy}
          />
        </section>

        <div className="sp__stepsHead">
          <Hint label="How to change your steps" title="Your steps">
            Click a step name to change it. Click a picture to hide private details, or drag
            it to another step (or press Alt with ↑ or ↓). “Add step below” makes an empty step; “Delete step” removes one.
          </Hint>
          <div className="sp__countsRow">
            <span>
              {plural(session.phases.length, "step")} ·{" "}
              {plural(review.keptCaptures.length, "screenshot")}
              {review.totalMasks > 0
                ? ` · ${review.totalMasks} hidden ${review.totalMasks === 1 ? "area" : "areas"}`
                : ""}
            </span>
            {hosts.length > 0 && (
              <span className="sp__sites" data-testid="included-sites">
                Sites: {hosts.join(", ")}
              </span>
            )}
          </div>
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

        <p className="sp__srOnly" role="status">
          {moveNote}
        </p>

        <ol className="sp__list">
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
                onMoveCapture={moveShot}
                onKeyMove={(captureId, target) => {
                  moveShot(captureId, target);
                  setFocusShot(captureId);
                }}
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
          <section ref={confirmRef} className="sp__confirm" aria-label="Confirm before sending">
            <h3 className="sp__confirmTitle">Ready to send?</h3>
            <p className="sp__note">TeachOnce and its AI receive:</p>
            <ul className="sp__sendList">
              <li>
                {plural(session.phases.length, "step")} and{" "}
                {plural(review.keptCaptures.length, "screenshot")}
              </li>
              <li>Where you clicked and typed, not what you typed</li>
              <li>Button names and website addresses</li>
              <li>Your workflow name, step names, notes and picture descriptions</li>
            </ul>
            <p className="sp__note">Screenshots show everything you did not black out.</p>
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

/** Dragging near the top or bottom of the list scrolls it. */
function scrollWhileDragging(e: DragEvent<HTMLDivElement>) {
  if (!e.dataTransfer.types.includes(CAPTURE_DRAG)) return;
  const box = e.currentTarget.getBoundingClientRect();
  const edge = 80;
  if (e.clientY < box.top + edge) e.currentTarget.scrollBy(0, -14);
  else if (e.clientY > box.bottom - edge) e.currentTarget.scrollBy(0, 14);
}

const HINT_MS = 8000;

/** Help behind a "?": shows on click, closes by itself, the icon stays. */
function Hint({
  label,
  title,
  children,
}: {
  label: string;
  title?: string;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const id = window.setTimeout(() => setOpen(false), HINT_MS);
    return () => window.clearTimeout(id);
  }, [open]);

  return (
    <div className="sp__hint">
      <div className="sp__hintRow">
        {title && <h2 className="sp__sectionTitle">{title}</h2>}
        <button
          type="button"
          className="sp__helpBtn"
          aria-label={label}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          ?
        </button>
      </div>
      {open && (
        <p className="sp__tip" role="status">
          <span>{children}</span>
        </p>
      )}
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
  const openTour = useContext(TourContext);
  return (
    <header className="sp__head">
      <div className="sp__brandRow">
        <span className="sp__brand">TeachOnce</span>
        <span className="sp__brandRight">
          {phaseCount > 0 && (
            <span className="sp__count">{plural(phaseCount, "step")}</span>
          )}
          {openTour && (
            <button type="button" className="sp__textBtn" onClick={openTour}>
              Show tour
            </button>
          )}
        </span>
      </div>
      <h1 className="sp__title">{title}</h1>
      <p className="sp__desc">{description}</p>
    </header>
  );
}

/** A step name that visibly is a field: click it, type, press Enter. */
function StepTitle({
  index,
  title,
  disabled,
  onRename,
}: {
  index: number;
  title: string;
  disabled?: boolean;
  onRename: (title: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(title);
  useEffect(() => setDraft(title), [title]);

  if (!editing) {
    return (
      <button
        type="button"
        className="sp__titleField"
        aria-label={`Rename step ${index}: ${title}`}
        title="Change the step name"
        disabled={disabled}
        onClick={() => setEditing(true)}
      >
        <span className="sp__cardTitle">{title}</span>
        <Icon name="pencil" size={14} />
      </button>
    );
  }
  return (
    <input
      className="sp__rename"
      aria-label={`Rename step ${index}`}
      autoFocus
      value={draft}
      onFocus={(e) => e.target.select()}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => {
        setEditing(false);
        if (draft.trim() && draft.trim() !== title) onRename(draft.trim());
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
  onMoveCapture,
  onKeyMove,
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
  onMoveCapture: (captureId: string, targetStep: number) => void;
  onKeyMove: (captureId: string, targetStep: number) => void;
  onAddStep: () => void;
  hasContent: boolean;
  onRemoveStep: () => void;
  onDeleteContents: () => void;
  onRename: (title: string) => void;
  onOpenCapture: (captureId: string) => void;
  onRemoveCapture: (captureId: string) => void;
  onRemoveLabel: (label: string) => void;
}) {
  const [over, setOver] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const neighbour = index === 1 ? 2 : index - 1;

  return (
    <li
      className="sp__step"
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
        if (data && !busy) onMoveCapture(data, index - 1);
      }}
    >
      <span className="sp__index">{index}</span>
      <div className="sp__card">
      <StepTitle index={index} title={title} disabled={busy} onRename={onRename} />
      <span className="sp__cardMeta">{plural(captures.length, "screenshot")}</span>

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
                draggable={!busy}
                data-capture={cap.id}
                title="Drag, or press Alt with ↑ or ↓, to move it to another step"
                onKeyDown={(e) => {
                  const by = e.key === "ArrowUp" ? -1 : e.key === "ArrowDown" ? 1 : 0;
                  if (!e.altKey || !by || busy) return;
                  e.preventDefault();
                  onKeyMove(cap.id, index - 1 + by);
                }}
                onDragStart={(e) => {
                  e.dataTransfer.setData(CAPTURE_DRAG, cap.id);
                  /* The ghost is the picture and its black boxes: no number, no ×, no blank strip. */
                  const box = e.currentTarget.querySelector("img")?.parentElement;
                  if (box) e.dataTransfer.setDragImage(box, box.offsetWidth / 2, box.offsetHeight / 2);
                }}
              >
                <div className="sp__gridFrame">
                  <span className="sp__gridNumber" aria-hidden="true">
                    {ci + 1}
                  </span>
                  <EvidenceThumbnail
                    src={cap.thumb}
                    redacted={maskCount > 0}
                    regions={capRegions}
                    overlayLabel=""
                    label={`Step ${index} · ${title}, screenshot ${ci + 1}${
                      maskCount > 0 ? ` (${plural(maskCount, "redaction")})` : ""
                    }`}
                    onClick={() => {
                      if (!busy) onOpenCapture(cap.id);
                    }}
                  />
                  <button
                    type="button"
                    className="sp__gridRemove"
                    aria-label={`Remove screenshot ${ci + 1} from step ${index}`}
                    title="Remove this picture"
                    disabled={busy}
                    onClick={() => onRemoveCapture(cap.id)}
                  >
                    <Icon name="close" size={14} />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {labels.length > 0 && (
        <div className="sp__stepLabels">
          <p className="sp__labelsTitle">Button names sent with this step</p>
          <p className="sp__labelsNote">Press × to leave a name out of every step.</p>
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

      {/* Right above "Delete step", so the question shows where the press was. */}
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

      <div className="sp__stepFoot">
        <button
          type="button"
          className="sp__textBtn"
          aria-label={`Add step below step ${index}`}
          disabled={busy}
          onClick={onAddStep}
        >
          <Icon name="plus" size={13} /> Add step below
        </button>
        {stepCount > 1 && (
          <button
            type="button"
            className="sp__textBtn"
            aria-label={`Delete step ${index}`}
            aria-expanded={hasContent ? deleting : undefined}
            disabled={busy}
            onClick={() => (hasContent ? setDeleting(!deleting) : onRemoveStep())}
          >
            <Icon name="minus" size={13} /> Delete step
          </button>
        )}
      </div>
      </div>
    </li>
  );
}
