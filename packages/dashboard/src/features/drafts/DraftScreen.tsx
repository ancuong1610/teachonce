import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";

import { Icon, type IconName } from "@teachonce/shared";

import { Button, Making, Surface } from "@/components/ui";
import fieldStyles from "@/components/ui/Field.module.css";

import {
  decide,
  forgetRecording,
  getDraft,
  recordingOfDraft,
  rememberRecordingForDraft,
  requestChange,
  sendAnswers,
  startTrial,
  type Draft,
  type DraftStep,
  type TrialStep,
} from "./api";
import { DraftPage, Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import { ActivationGate, type Refusal } from "./ActivationGate";
import { StepTabs } from "./StepTabs";
import { LastRunsSection } from "./LastRunsSection";
import {
  QuestionsForm,
  suggestionValue,
  toAnswers,
  validate,
  type FormErrors,
  type FormValues,
} from "./QuestionsForm";
import { PreviewSection } from "./PreviewSection";
import { ReconnectAsk } from "./ReconnectAsk";
import { RunItSection } from "./RunItSection";
import type { RunRecord } from "./runsApi";
import { ScheduleSection } from "./ScheduleSection";
import { useDraft } from "./useDraft";

const MAX_QUESTIONS = 5;
const MAX_CHANGE_LENGTH = 500;
const SHOW_COUNTER_AT = 400;

const CHANGE_HINT = "For example: only invoices from Acme, or leave out the subject column";
const REPLACE_BANNER = "Your current workflow stays as it is until you approve this one.";

const TRY_IT_SENTENCE_EXCEL =
  "This reads up to 5 emails and adds rows to your test Excel file. It does not send email or change your inbox.";

const APP_NAME = { gmail: "Gmail", excel: "Excel", sheets: "Google Sheets" } as const;

const REACHED: Partial<Record<Draft["status"], number>> = {
  drafting: 0,
  needs_answers: 1,
  ready: 2,
  testing: 2,
  tested: 2,
  approved: 3,
};

/* The server does not send answers back, so this browser tab keeps them. */
const answersKey = (draftId: string) => `teachonce:answers:${draftId}`;

function rememberAnswers(draftId: string, answers: [string, string][]): void {
  try {
    sessionStorage.setItem(answersKey(draftId), JSON.stringify(answers));
  } catch {
    /* Full or blocked storage must not stop the answers being sent. */
  }
}

function readAnswers(draftId: string): [string, string][] {
  try {
    return JSON.parse(sessionStorage.getItem(answersKey(draftId)) ?? "[]") as [string, string][];
  } catch {
    return [];
  }
}

function shownAnswer(value: unknown): string {
  if (value === true || value === "true") return "Yes";
  if (value === false || value === "false") return "No";
  return Array.isArray(value) ? value.join(", ") : String(value ?? "");
}

function appName(step: DraftStep): string {
  return step.app ? APP_NAME[step.app] : "";
}

/** The warning is words first: colour only backs it up. */
function effectText(step: DraftStep): string {
  const app = appName(step);
  if (step.effect === "send") return step.app === "gmail" || !step.app ? "Sends email" : `Sends from ${app}`;
  if (step.effect === "write") return app ? `Writes to ${app}` : "Writes data";
  return "Only reads";
}

/** The steps, and after a test what happened at each one, in a single list. */
export function Steps({ steps, results }: { steps: DraftStep[]; results?: TrialStep[] }) {
  return (
    <ol className={styles.steps} role="list">
      {steps.map((s, i) => {
        const result = results?.find((r) => r.id === s.id);
        const res = result ? (STEP_RESULT[result.status] ?? STEP_RESULT.skipped) : null;
        return (
          <li key={s.id} className={styles.step} data-status={result?.status}>
            <span className={styles.stepNo} aria-hidden="true">
              {res ? <Icon name={res.icon} size={18} /> : i + 1}
            </span>
            <span className={styles.stepBody}>
              <span className={styles.stepLabel}>{s.label}</span>
              {s.origin === "added" && (
                <span className={styles.stepOrigin}>Added by TeachOnce</span>
              )}
              {res && (
                <span className={styles.outcome}>
                  <strong>{res.word}</strong>
                  {result?.summary && <span>{result.summary}</span>}
                </span>
              )}
              {!results && (
                <span className={styles.stepMeta}>
                  {s.effect === "read" && s.app && (
                    <span className={styles.effect}>
                      <Icon name={s.app === "gmail" ? "mail" : "table"} size={13} />
                      {appName(s)}
                    </span>
                  )}
                  <span className={styles.effect} data-effect={s.effect}>
                    {s.effect !== "read" && <Icon name={s.effect === "send" ? "send" : "pencil"} size={13} />}
                    {effectText(s)}
                  </span>
                </span>
              )}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

const STEP_RESULT = {
  succeeded: { word: "Worked", icon: "check-circle" },
  failed: { word: "Failed", icon: "close" },
  skipped: { word: "Skipped", icon: "clock" },
} as const;

function TrialNotes({ draft }: { draft: Draft }) {
  const t = draft.trialResult;
  if (!t) return null;
  const rows = typeof t.rowsWritten === "number" ? t.rowsWritten : null;
  return (
    <>
      {rows !== null && (
        <p className={styles.rows}>
          Rows added to your test file: <strong>{rows}</strong>
        </p>
      )}
      {t.message && <p className={styles.body}>{t.message}</p>}
    </>
  );
}

function markFor(draft: Draft): { icon: IconName; tone: "plain" | "good" | "bad" } {
  switch (draft.status) {
    case "drafting":
      return { icon: "clock", tone: "plain" };
    case "needs_answers":
      return { icon: "pencil", tone: "plain" };
    case "ready":
    case "testing":
      return { icon: "flask", tone: "plain" };
    case "tested":
      return draft.trialResult?.status === "succeeded"
        ? { icon: "check-circle", tone: "good" }
        : { icon: "close", tone: "bad" };
    case "approved":
      return { icon: "shield-check", tone: "good" };
    case "replaced":
      return { icon: "refresh", tone: "plain" };
    default:
      return { icon: "close", tone: "bad" };
  }
}

function titleFor(draft: Draft): string {
  switch (draft.status) {
    case "drafting":
      return "Working out your workflow";
    case "needs_answers":
      return draft.replacesDraftId ? "Check this change" : "Check these before you try it";
    case "ready":
      return "Your workflow is ready to try";
    case "testing":
      return "Trying your workflow";
    case "tested":
      return draft.trialResult?.status === "succeeded" ? "The test finished" : "The test did not work";
    case "approved":
      return "Approved";
    case "replaced":
      return "Replaced by a newer version";
    case "rejected":
      return "Rejected";
    default:
      return "This didn't work";
  }
}

interface ChangeSectionProps {
  message: string;
  error: string | null;
  busy: boolean;
  onChange: (value: string) => void;
  onSubmit: () => void;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
}

function ChangeSection({ message, error, busy, onChange, onSubmit, inputRef }: ChangeSectionProps) {
  const id = useId();
  const helpId = `${id}-help`;
  const countId = `${id}-count`;
  const showCounter = message.length >= SHOW_COUNTER_AT;
  const describedBy = showCounter ? `${helpId} ${countId}` : helpId;

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit();
  };

  return (
    <section aria-labelledby="change-h" className={styles.section}>
      <h2 id="change-h" className={styles.h2}>
        Change something
      </h2>
      <Surface padding="lg" className={styles.card}>
        <form noValidate onSubmit={handleSubmit} className={styles.changeForm}>
          <div className={fieldStyles.field} data-disabled={busy ? "true" : undefined}>
            <label className={fieldStyles.label} htmlFor={id}>
              What would you like to change?
            </label>
            <textarea
              ref={inputRef}
              id={id}
              className={`${fieldStyles.control} ${fieldStyles.textarea}`}
              maxLength={MAX_CHANGE_LENGTH}
              value={message}
              disabled={busy}
              aria-invalid={error ? true : undefined}
              aria-describedby={describedBy}
              data-error={error ? "true" : undefined}
              onChange={(e) => onChange(e.target.value)}
            />
            <div className={fieldStyles.textareaFoot}>
              <p id={helpId} className={`${fieldStyles.helper} ${error ? fieldStyles.helperError : ""}`}>
                {error ?? CHANGE_HINT}
              </p>
              {showCounter && (
                <span id={countId} className={fieldStyles.counter} aria-live="polite">
                  {message.length} / {MAX_CHANGE_LENGTH}
                </span>
              )}
            </div>
          </div>
          <div className={styles.actions}>
            <Button type="submit" variant="secondary" size="lg" disabled={busy}>
              {busy ? "Sending…" : "Show me the change"}
            </Button>
          </div>
        </form>
      </Surface>
    </section>
  );
}

export function DraftScreen() {
  const { draftId = "" } = useParams();
  const navigate = useNavigate();
  /* What a row in the list was pressed for, and when. */
  const { pathname, state } = useLocation();
  const asked = state as { want?: "run" | "schedule"; at?: number } | null;
  /* Used once: a reload or a tab switch must not ask again. */
  const answeredAsk = useCallback(
    () => navigate(pathname, { replace: true, state: null }),
    [navigate, pathname],
  );
  const runAsk = asked?.want === "run" ? asked.at : undefined;
  const scheduleAsk = asked?.want === "schedule" ? asked.at : undefined;
  const { view, lostContact, notice, busy, reload, run } = useDraft(draftId);

  /* Answers live here, not in the form, so they survive every change of state
     — including the one after a rejected answer. */
  const [values, setValues] = useState<FormValues>({});
  const [errors, setErrors] = useState<FormErrors>({});
  const [formProblem, setFormProblem] = useState<string | null>(null);
  const [changeMessage, setChangeMessage] = useState("");
  const [changeError, setChangeError] = useState<string | null>(null);
  const [runsRefreshKey, setRunsRefreshKey] = useState(0);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [needsReviewRun, setNeedsReviewRun] = useState<RunRecord | null>(null);
  const [switchUnfinished, setSwitchUnfinished] = useState(false);
  /* A tab the person opened; null follows the workflow. */
  const [picked, setPicked] = useState<number | null>(null);
  const changeInputRef = useRef<HTMLTextAreaElement | null>(null);
  const noticeRef = useRef<HTMLParagraphElement | null>(null);
  const checkedSwitchRef = useRef<string | null>(null);

  useEffect(() => {
    if (notice) noticeRef.current?.scrollIntoView?.({ block: "nearest" });
  }, [notice]);

  useEffect(() => {
    setValues({});
    setErrors({});
    setFormProblem(null);
    setChangeMessage("");
    setChangeError(null);
    setRunsRefreshKey(0);
    setActiveRunId(null);
    setNeedsReviewRun(null);
    setSwitchUnfinished(false);
    checkedSwitchRef.current = null;
  }, [draftId]);

  const bumpRuns = useCallback(() => setRunsRefreshKey((k) => k + 1), []);
  const handleActiveRun = useCallback((id: string | null) => setActiveRunId(id), []);
  const handleNeedsReview = useCallback((run: RunRecord | null) => setNeedsReviewRun(run), []);
  const handleRunAcknowledged = useCallback(() => {
    setNeedsReviewRun(null);
    setRunsRefreshKey((k) => k + 1);
  }, []);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  useEffect(() => setRefusal(null), [draftId]);
  const refuse = useCallback(
    (code: string, app: string | null) => setRefusal({ code, app, at: Date.now() }),
    [],
  );
  const handleConflictReload = useCallback(() => {
    void reload();
  }, [reload]);

  const currentDraft = view.kind === "ok" && view.draft.draftId === draftId ? view.draft : null;
  const switchKey =
    currentDraft && currentDraft.status === "approved" && currentDraft.replacesDraftId
      ? `${currentDraft.draftId}:${currentDraft.replacesDraftId}`
      : null;

  useEffect(() => {
    if (!switchKey || !currentDraft?.replacesDraftId) {
      setSwitchUnfinished(false);
      return;
    }
    if (checkedSwitchRef.current === switchKey) return;
    checkedSwitchRef.current = switchKey;
    const oldId = currentDraft.replacesDraftId;
    getDraft(oldId)
      .then((oldDraft) => {
        if (checkedSwitchRef.current !== switchKey) return;
        setSwitchUnfinished(oldDraft.status === "approved");
      })
      .catch(() => {
        /* 404 or any other error: show nothing, offer nothing, keep the page usable. */
        if (checkedSwitchRef.current !== switchKey) return;
        setSwitchUnfinished(false);
      });
  }, [switchKey, currentDraft?.replacesDraftId]);

  useEffect(() => {
    if (!currentDraft || currentDraft.status !== "needs_answers") return;
    const qs = currentDraft.questions.slice(0, MAX_QUESTIONS);
    setValues((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const q of qs) {
        if (Object.prototype.hasOwnProperty.call(next, q.id)) continue;
        const sug = suggestionValue(q);
        if (sug !== null) {
          next[q.id] = sug;
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [currentDraft]);

  /* The list beside this page reads the same drafts. */
  const changed = currentDraft ? `${currentDraft.status}:${currentDraft.revision}` : null;
  useEffect(() => {
    if (changed) window.dispatchEvent(new Event("teachonce:drafts-changed"));
  }, [changed]);

  /* A run that started or ended changes the row too. */
  useEffect(() => {
    window.dispatchEvent(new Event("teachonce:drafts-changed"));
  }, [runsRefreshKey, activeRunId]);

  useEffect(() => setPicked(null), [draftId, currentDraft?.status, runAsk, scheduleAsk]);

  const recording = recordingOfDraft(draftId);
  const toLibrary = useCallback(() => navigate("/library", { state: { list: true } }), [navigate]);
  const recordAgain = useCallback(
    () => navigate("/library", { state: { list: true, openNew: true } }),
    [navigate],
  );
  const startAgain = useCallback(() => {
    if (!recording) return;
    forgetRecording(recording);
    navigate(`/drafts/new?recording=${encodeURIComponent(recording)}`, { replace: true });
  }, [recording, navigate]);

  if (view.kind === "loading") {
    return (
      <DraftPage title="Loading your workflow" focusKey="loading">
        <Surface padding="lg" className={styles.card}>
          <p className={styles.working}>
            <Spinner />
            Just a moment.
          </p>
        </Surface>
      </DraftPage>
    );
  }

  if (view.kind === "notfound" || view.kind === "unreachable") {
    const gone = view.kind === "notfound";
    return (
      <DraftPage title={gone ? "We can't find this workflow" : "TeachOnce isn't responding"} focusKey={view.kind}>
        <Surface padding="lg" className={styles.card}>
          <p className={styles.body}>
            {gone
              ? "It may have been removed, or this link is not complete."
              : "Your work is safe. Check that TeachOnce is running and your connection works, then try again."}
          </p>
          <div className={styles.actions}>
            {gone && recording ? (
              <Button variant="primary" size="lg" onClick={startAgain}>
                Start again
              </Button>
            ) : (
              !gone && (
                <Button variant="primary" size="lg" onClick={() => void reload()}>
                  Try again
                </Button>
              )
            )}
            <Button size="lg" onClick={toLibrary}>
              Go to library
            </Button>
          </div>
        </Surface>
      </DraftPage>
    );
  }

  const draft = view.draft;
  const isSheets = draft.steps.some((s) => s.app === "sheets");
  const trialOk = draft.trialResult?.status === "succeeded";
  const questions = draft.questions.slice(0, MAX_QUESTIONS);
  const invalidAnswer = draft.status === "needs_answers" && draft.error?.code === "invalid_answer";
  const replacesDraftId = draft.replacesDraftId || null;
  const showBackLink =
    replacesDraftId !== null &&
    draft.status !== "needs_answers" &&
    draft.status !== "failed" &&
    draft.status !== "replaced";
  const showReplaceNote =
    replacesDraftId !== null && draft.status !== "approved" && draft.status !== "replaced";
  const reached = REACHED[draft.status] ?? null;
  const shown = picked ?? reached;
  /* A stopped or replaced workflow has no tabs and shows what it has. */
  const on = (tab: number) => shown === null || shown === tab;
  const answered = readAnswers(draft.draftId);
  const canRequestChange =
    draft.status === "ready" || draft.status === "tested" || draft.status === "approved";

  const backToOld = () => {
    if (!replacesDraftId) return;
    navigate(`/drafts/${encodeURIComponent(replacesDraftId)}`);
  };

  const keepAsItWas = async () => {
    if (!replacesDraftId) return;
    const r = await run(() => decide(draft.draftId, draft.revision, "reject"), { skipReload: true });
    if (r === "ok") navigate(`/drafts/${encodeURIComponent(replacesDraftId)}`);
  };

  const submitChange = async () => {
    const trimmed = changeMessage.trim();
    if (!trimmed) {
      setChangeError("Write what you would like to change first.");
      requestAnimationFrame(() => changeInputRef.current?.focus());
      return;
    }
    setChangeError(null);
    let newDraftId: string | null = null;
    const r = await run(
      async () => {
        const res = await requestChange(draft.draftId, draft.revision, trimmed);
        newDraftId = res.draftId;
        return res;
      },
      {
        skipReload: true,
        rejectedMessage: "TeachOnce could not use that message. Please check what you wrote and try again.",
      },
    );
    if (r === "ok" && newDraftId) {
      if (recording) rememberRecordingForDraft(newDraftId, recording);
      navigate(`/drafts/${encodeURIComponent(newDraftId)}`);
    }
  };

  const submitAnswers = async () => {
    const found = validate(questions, values);
    setErrors(found);
    setFormProblem(null);
    if (Object.keys(found).length > 0) {
      requestAnimationFrame(() =>
        document
          .querySelector<HTMLElement>(
            'form input[aria-invalid="true"], form select[aria-invalid="true"], form textarea[aria-invalid="true"]',
          )
          ?.focus(),
      );
      return;
    }
    rememberAnswers(
      draft.draftId,
      questions.map((q) => [q.text, shownAnswer(values[q.id])]),
    );
    const r = await run(() => sendAnswers(draft.draftId, draft.revision, toAnswers(questions, values)));
    if (r === "rejected") setFormProblem("TeachOnce could not use one of your answers. Please check them. Your answers are still here.");
  };

  const tryIt = () => void run(() => startTrial(draft.draftId, draft.revision));
  const reject = () => void run(() => decide(draft.draftId, draft.revision, "reject"));
  /* "No" at the preview: start the change message for the person to finish. */
  const pointAtWrong = (column: string | null) => {
    setChangeMessage(column ? `The "${column}" column is wrong: ` : "It reads the wrong emails: ");
    setChangeError(null);
    requestAnimationFrame(() => {
      const box = changeInputRef.current;
      box?.focus();
      box?.setSelectionRange(box.value.length, box.value.length);
    });
  };
  const approve = () => {
    /* Only a test that worked can be approved, whatever the server allows. */
    if (draft.status !== "tested" || !trialOk) return;
    void run(() => decide(draft.draftId, draft.revision, "approve"), { reloadOn503: true });
  };
  const finishSwitching = async () => {
    const r = await run(() => decide(draft.draftId, draft.revision, "approve"), { reloadOn503: true });
    if (r === "ok") setSwitchUnfinished(false);
  };

  const announce =
    draft.status === "needs_answers"
      ? `${questions.length} ${questions.length === 1 ? "question needs" : "questions need"} your answer.`
      : titleFor(draft);

  return (
    <DraftPage
      title={titleFor(draft)}
      tabs={
        reached === null || shown === null ? null : (
          <StepTabs reached={reached} shown={shown} onShow={setPicked} />
        )
      }
      announce={announce}
      mark={markFor(draft)}
      focusKey={`${draft.status}:${draft.trialResult?.status ?? ""}`}
    >
      {switchUnfinished && (
        <p role="alert" className={`${styles.problem} ${styles.switchBanner}`}>
          <Icon name="info" size={16} />
          <span>Almost done. Your old version is still switched on.</span>
          <Button variant="primary" size="sm" disabled={busy} onClick={() => void finishSwitching()}>
            Finish switching
          </Button>
        </p>
      )}
      {lostContact && (
        <p role="status" className={styles.note}>
          <Icon name="info" size={16} />
          <span>We lost contact with TeachOnce. We keep trying.</span>
          <Button size="sm" variant="ghost" onClick={() => void reload()}>
            Try now
          </Button>
        </p>
      )}
      {notice && (
        <p ref={noticeRef} role="alert" className={styles.problem}>
          <Icon name="info" size={16} />
          <span>{notice}</span>
        </p>
      )}
      {showReplaceNote && (
        <p role="status" className={styles.note}>
          <Icon name="info" size={16} />
          <span>{REPLACE_BANNER}</span>
        </p>
      )}
      {showBackLink && replacesDraftId && (
        <Link to={`/drafts/${encodeURIComponent(replacesDraftId)}`} className={styles.backLink}>
          {/* Once this one is approved, the linked draft is no longer the current one. */}
          {draft.status === "approved" ? "View the previous version" : "Back to your current workflow"}
        </Link>
      )}
      {draft.status !== "replaced" && draft.status !== "rejected" && (
        <ReconnectAsk
          key={draft.draftId}
          apps={draft.steps.flatMap((s) => (s.app ? [s.app] : []))}
          refreshKey={`${draft.status}:${draft.revision}:${runsRefreshKey}:${activeRunId}`}
        />
      )}

      {draft.status === "drafting" && on(0) && (
        <Surface padding="lg" className={styles.card}>
          <Making phase="working" stalled={lostContact} />
        </Surface>
      )}

      {draft.status === "failed" && (
        <Surface padding="lg" className={`${styles.card} ${styles.failed}`}>
          <h2 className={styles.h2}>{draft.error?.code === "task_not_supported" ? "One more thing is needed" : "What happened"}</h2>
          <p className={styles.failedText}>
            {draft.error?.message || "TeachOnce could not finish. Nothing was switched on."}
          </p>
          <div className={styles.actions}>
            {replacesDraftId && draft.canRetryTrial === true ? (
              <>
                <Button variant="primary" size="lg" icon="flask" disabled={busy} onClick={tryIt}>
                  Try again
                </Button>
                <Button size="lg" variant="secondary" onClick={backToOld}>
                  Back to your workflow
                </Button>
              </>
            ) : replacesDraftId ? (
              <>
                <Button variant="primary" size="lg" onClick={backToOld}>
                  Back to your workflow
                </Button>
                <Button size="lg" variant="secondary" onClick={toLibrary}>
                  Go to library
                </Button>
              </>
            ) : draft.canRetryTrial === true ? (
              <>
                <Button variant="primary" size="lg" icon="flask" disabled={busy} onClick={tryIt}>
                  Try again
                </Button>
                <Button size="lg" disabled={busy} onClick={reject}>
                  Reject
                </Button>
              </>
            ) : (
              <>
                {/* Running the same recording again would be refused again. */}
                {["task_not_supported", "record_again", "recording_too_long"].includes(draft.error?.code ?? "") ? (
                  <Button variant="primary" size="lg" onClick={recordAgain}>
                    Record again
                  </Button>
                ) : (
                  recording && (
                    <Button variant="primary" size="lg" onClick={startAgain}>
                      Start again
                    </Button>
                  )
                )}
                <Button size="lg" variant="secondary" onClick={toLibrary}>
                  Go to library
                </Button>
              </>
            )}
          </div>
        </Surface>
      )}

      {draft.goal && (
        <p className={styles.goal}>
          <span className={styles.goalLabel}>What it does</span>
          {draft.goal}
        </p>
      )}

      {draft.steps.length > 0 && (on(0) || shown === 2) && (
        <section aria-labelledby="steps-h" className={styles.section}>
          <h2 id="steps-h" className={styles.h2}>
            {shown === 2 && draft.trialResult ? "What happened" : "Steps"}
          </h2>
          <Steps
            steps={draft.steps}
            results={shown === 2 ? draft.trialResult?.steps : undefined}
          />
          {shown === 2 && draft.trialResult && <TrialNotes draft={draft} />}
        </section>
      )}

      {shown === 1 && draft.status === "needs_answers" && (
        <>
          {draft.steps.length > 0 && (
            <section aria-labelledby="und-h" className={styles.section}>
              <h2 id="und-h" className={styles.h2}>
                What TeachOnce understood
              </h2>
              <Steps steps={draft.steps} />
              <p className={styles.body}>
                Something wrong or missing? Answer what you can. You can ask for a change at Try.
              </p>
            </section>
          )}
          <section aria-labelledby="q-h" className={styles.section}>
          <h2 id="q-h" className={styles.h2}>
            Your answers
          </h2>
          <Surface padding="lg" className={styles.card}>
            <QuestionsForm
              questions={questions}
              values={values}
              errors={errors}
              busy={busy}
              problem={
                formProblem ??
                (invalidAnswer
                  ? "TeachOnce could not use one of your answers. Please check them. Your answers are still here."
                  : null)
              }
              onChange={(id, v) => {
                setValues((prev) => ({ ...prev, [id]: v }));
                setErrors((prev) => {
                  if (!prev[id]) return prev;
                  const { [id]: _drop, ...rest } = prev;
                  return rest;
                });
              }}
              onSubmit={() => void submitAnswers()}
              secondaryAction={
                replacesDraftId
                  ? { label: "Keep it as it was", onClick: () => void keepAsItWas() }
                  : undefined
              }
            />
          </Surface>
          </section>
        </>
      )}

      {shown === 1 && draft.status !== "needs_answers" && (
        <section aria-labelledby="a-h" className={styles.section}>
          <h2 id="a-h" className={styles.h2}>
            Your answers
          </h2>
          {answered.length > 0 ? (
            <dl className={styles.answers}>
              {answered.map(([question, answer]) => (
                <div key={question}>
                  <dt className={styles.goalLabel}>{question}</dt>
                  <dd className={styles.body}>{answer}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <p className={styles.body}>
              {draft.status === "drafting"
                ? "TeachOnce is working with your answers."
                : "Your answers are part of the steps now. To change one, ask for a change at Try."}
            </p>
          )}
        </section>
      )}

      {on(2) && (draft.status === "ready" || draft.status === "tested") && (
        <section aria-labelledby="try-h" className={styles.section}>
          {draft.error && (
            <p role="status" className={styles.note}>
              <Icon name="info" size={16} />
              <span>{draft.error.message}</span>
            </p>
          )}
          {(draft.status === "ready" || !trialOk) && isSheets && (
            <PreviewSection
              key={`${draft.draftId}:${draft.revision}:${draft.status}`}
              draftId={draft.draftId}
              revision={draft.revision}
              busy={busy}
              onTry={tryIt}
              onReject={reject}
              onWrong={pointAtWrong}
            />
          )}
          {(draft.status === "ready" || !trialOk) && !isSheets && (
            <Surface padding="lg" className={styles.card}>
              <h2 id="try-h" className={styles.h2}>
                {draft.status === "ready" ? "Try it" : "Try again"}
              </h2>
              <p className={styles.body}>{TRY_IT_SENTENCE_EXCEL}</p>
              <div className={styles.actions}>
                <Button variant="primary" size="lg" icon="flask" disabled={busy} onClick={tryIt}>
                  {draft.status === "ready" ? "Try it" : "Try again"}
                </Button>
                <Button size="lg" disabled={busy} onClick={reject}>
                  Reject
                </Button>
              </div>
            </Surface>
          )}
          {draft.status === "tested" && trialOk && (
            <Surface padding="lg" className={styles.card}>
              <h2 id="try-h" className={styles.h2}>
                Your decision
              </h2>
              <p className={styles.body}>
                Approving saves this workflow as ready. It runs only when you press Run now, or every day if you switch that on below.
              </p>
              <div className={styles.actions}>
                <Button variant="primary" size="lg" icon="check" disabled={busy} onClick={approve}>
                  Approve
                </Button>
                <Button size="lg" disabled={busy} onClick={reject}>
                  Reject
                </Button>
              </div>
            </Surface>
          )}
          {draft.status === "tested" && !trialOk && (
            <p className={styles.note}>
              <Icon name="lock" size={16} />
              <span>Approving is only possible after a test that worked.</span>
            </p>
          )}
        </section>
      )}

      {on(2) && draft.status === "testing" && (
        <Surface padding="lg" className={styles.card}>
          <p className={styles.working}>
            <Spinner />
            TeachOnce is trying your workflow on your test file. You don't need to do anything.
          </p>
        </Surface>
      )}

      {on(3) && draft.status === "approved" && (
        <>
          <Surface padding="lg" className={styles.card}>
            <p className={styles.body}>
              It runs only when you press Run now, or every day if you switch that on below.
            </p>
            <div className={styles.actions}>
              <Button size="lg" onClick={toLibrary}>
                Go to library
              </Button>
            </div>
          </Surface>
          {!switchUnfinished &&
            (() => {
              const run = (
                <RunItSection
                  ask={draft.draftId === draftId ? runAsk : undefined}
                  onAsked={answeredAsk}
                  draftId={draft.draftId}
                  revision={draft.revision}
                  spreadsheetApp={isSheets ? "sheets" : "excel"}
                  activeRunId={activeRunId}
                  needsReviewRun={needsReviewRun}
                  onRunStarted={bumpRuns}
                  onRunFinished={bumpRuns}
                  onRunAcknowledged={handleRunAcknowledged}
                  onConflict={handleConflictReload}
                  onRefused={isSheets ? refuse : undefined}
                />
              );
              const schedule = (onlyIfOn: boolean) => (
                <ScheduleSection
                  ask={draft.draftId === draftId && !onlyIfOn ? scheduleAsk : undefined}
                  onAsked={answeredAsk}
                  draftId={draft.draftId}
                  revision={draft.revision}
                  onConflict={handleConflictReload}
                  onRefused={isSheets ? refuse : undefined}
                  onlyIfOn={onlyIfOn}
                />
              );
              if (!isSheets) {
                return (
                  <>
                    {run}
                    {schedule(false)}
                  </>
                );
              }
              return (
                <ActivationGate
                  key={`${draft.draftId}:${draft.revision}`}
                  draftId={draft.draftId}
                  revision={draft.revision}
                  refusal={refusal}
                  onRefusalSeen={() => setRefusal(null)}
                  ask={draft.draftId === draftId ? (runAsk ?? scheduleAsk) : undefined}
                  onAsked={answeredAsk}
                >
                  {(on) => (
                    <>
                      {/* A run that is going or needs a check stays reachable either way. */}
                      {(on || activeRunId || needsReviewRun) && run}
                      {schedule(!on)}
                    </>
                  )}
                </ActivationGate>
              );
            })()}
          <LastRunsSection
            draftId={draft.draftId}
            refreshKey={runsRefreshKey}
            onActiveRun={handleActiveRun}
            onNeedsReview={handleNeedsReview}
          />
        </>
      )}

      {draft.status === "replaced" && (
        <Surface padding="lg" className={styles.card}>
          <p className={styles.body}>
            This version no longer runs. Your newer version took over.
          </p>
          <div className={styles.actions}>
            {draft.replacedByDraftId && (
              <Button
                variant="primary"
                size="lg"
                onClick={() => navigate(`/drafts/${encodeURIComponent(draft.replacedByDraftId!)}`)}
              >
                Open the newer version
              </Button>
            )}
          </div>
        </Surface>
      )}

      {draft.status === "rejected" && (
        <Surface padding="lg" className={styles.card}>
          <p className={styles.body}>This workflow was not saved and nothing will run. You can start again from your recording.</p>
          <div className={styles.actions}>
            {recording && (
              <Button variant="primary" size="lg" onClick={startAgain}>
                Start again
              </Button>
            )}
            <Button size="lg" variant={recording ? "secondary" : "primary"} onClick={toLibrary}>
              Go to library
            </Button>
          </div>
        </Surface>
      )}

      {canRequestChange && (on(2) || on(3)) && (
        <ChangeSection
          message={changeMessage}
          error={changeError}
          busy={busy}
          inputRef={changeInputRef}
          onChange={(v) => {
            setChangeMessage(v);
            if (changeError) setChangeError(null);
          }}
          onSubmit={() => void submitChange()}
        />
      )}
    </DraftPage>
  );
}
