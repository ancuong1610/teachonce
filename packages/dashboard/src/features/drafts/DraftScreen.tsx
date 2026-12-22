import { useCallback, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { Icon } from "@teachonce/shared";

import { Button, Surface, type BadgeTone } from "@/components/ui";

import {
  decide,
  forgetRecording,
  recordingOfDraft,
  sendAnswers,
  startTrial,
  type Draft,
  type DraftStep,
} from "./api";
import { DraftPage, Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import {
  QuestionsForm,
  suggestionValue,
  toAnswers,
  validate,
  type FormErrors,
  type FormValues,
} from "./QuestionsForm";
import { useDraft } from "./useDraft";

const MAX_QUESTIONS = 5;

const TRY_IT_SENTENCE =
  "This reads up to 5 emails and adds rows to your test Excel file. It does not send email or change your inbox.";

const APP_NAME = { gmail: "Gmail", excel: "Excel", sheets: "Google Sheets" } as const;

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

function Steps({ steps }: { steps: DraftStep[] }) {
  return (
    <ol className={styles.steps} role="list">
      {steps.map((s, i) => (
        <li key={s.id} className={styles.step} data-effect={s.effect}>
          <span className={styles.stepNo} aria-hidden="true">
            {i + 1}
          </span>
          <span className={styles.stepBody}>
            <span className={styles.stepLabel}>{s.label}</span>
            <span className={styles.stepMeta}>
              {appName(s) && <span>{appName(s)}</span>}
              <span className={styles.effect} data-effect={s.effect}>
                {s.effect !== "read" && <Icon name={s.effect === "send" ? "send" : "pencil"} size={13} />}
                {effectText(s)}
              </span>
            </span>
          </span>
        </li>
      ))}
    </ol>
  );
}

const STEP_RESULT = {
  succeeded: { word: "Worked", icon: "check-circle" },
  failed: { word: "Failed", icon: "close" },
  skipped: { word: "Skipped", icon: "clock" },
} as const;

function TrialSummary({ draft }: { draft: Draft }) {
  const t = draft.trialResult;
  if (!t) return null;
  const rows = typeof t.rowsWritten === "number" ? t.rowsWritten : null;
  return (
    <section aria-labelledby="trial-h" className={styles.section}>
      <h2 id="trial-h" className={styles.h2}>
        What happened
      </h2>
      <ul className={styles.results} role="list">
        {t.steps.map((r, i) => {
          const known = draft.steps.find((s) => s.id === r.id);
          const res = STEP_RESULT[r.status] ?? STEP_RESULT.skipped;
          return (
            <li key={r.id} className={styles.result} data-status={r.status}>
              <Icon name={res.icon} size={18} />
              <span className={styles.stepBody}>
                <span className={styles.stepLabel}>
                  {i + 1}. {known?.label ?? `Step ${i + 1}`}
                </span>
                <span className={styles.stepMeta}>
                  <strong>{res.word}</strong>
                  {r.summary && <span>{r.summary}</span>}
                </span>
              </span>
            </li>
          );
        })}
      </ul>
      {rows !== null && (
        <p className={styles.rows}>
          Rows added to your test file: <strong>{rows}</strong>
        </p>
      )}
      {t.message && <p className={styles.body}>{t.message}</p>}
    </section>
  );
}

function chipFor(draft: Draft): { tone: BadgeTone; text: string } {
  switch (draft.status) {
    case "drafting":
      return { tone: "neutral", text: "Working" };
    case "needs_answers":
      return { tone: "warning", text: "Needs your answers" };
    case "ready":
      return { tone: "neutral", text: "Ready to try" };
    case "testing":
      return { tone: "neutral", text: "Trying it" };
    case "tested":
      return draft.trialResult?.status === "succeeded"
        ? { tone: "success", text: "Trial worked" }
        : { tone: "stopped", text: "Trial did not work" };
    case "approved":
      return { tone: "success", text: "Approved" };
    case "rejected":
      return { tone: "stopped", text: "Rejected" };
    default:
      return { tone: "stopped", text: "Stopped" };
  }
}

function titleFor(draft: Draft): string {
  switch (draft.status) {
    case "drafting":
      return "Working out your workflow";
    case "needs_answers":
      return "Check these before you try it";
    case "ready":
      return "Your workflow is ready to try";
    case "testing":
      return "Trying your workflow";
    case "tested":
      return draft.trialResult?.status === "succeeded" ? "The trial worked" : "The trial did not work";
    case "approved":
      return "Approved. It is not switched on yet.";
    case "rejected":
      return "Rejected";
    default:
      return "This didn't work";
  }
}

export function DraftScreen() {
  const { draftId = "" } = useParams();
  const navigate = useNavigate();
  const { view, lostContact, notice, busy, reload, run } = useDraft(draftId);

  /* Answers live here, not in the form, so they survive every change of state
     — including the one after a rejected answer. */
  const [values, setValues] = useState<FormValues>({});
  const [errors, setErrors] = useState<FormErrors>({});
  const [formProblem, setFormProblem] = useState<string | null>(null);

  useEffect(() => {
    setValues({});
    setErrors({});
    setFormProblem(null);
  }, [draftId]);

  const currentDraft = view.kind === "ok" && view.draft.draftId === draftId ? view.draft : null;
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

  const recording = recordingOfDraft(draftId);
  const toLibrary = useCallback(() => navigate("/library"), [navigate]);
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
  const trialOk = draft.trialResult?.status === "succeeded";
  const questions = draft.questions.slice(0, MAX_QUESTIONS);
  const invalidAnswer = draft.status === "needs_answers" && draft.error?.code === "invalid_answer";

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
    const r = await run(() => sendAnswers(draft.draftId, draft.revision, toAnswers(questions, values)));
    if (r === "rejected") setFormProblem("TeachOnce could not use one of your answers. Please check them. Your answers are still here.");
  };

  const tryIt = () => void run(() => startTrial(draft.draftId, draft.revision));
  const reject = () => void run(() => decide(draft.draftId, draft.revision, "reject"));
  const approve = () => {
    /* Only a trial that worked can be approved, whatever the server allows. */
    if (draft.status !== "tested" || !trialOk) return;
    void run(() => decide(draft.draftId, draft.revision, "approve"));
  };

  const announce =
    draft.status === "needs_answers"
      ? `${questions.length} ${questions.length === 1 ? "question needs" : "questions need"} your answer.`
      : titleFor(draft);

  return (
    <DraftPage
      title={titleFor(draft)}
      chip={chipFor(draft)}
      announce={announce}
      focusKey={`${draft.status}:${draft.trialResult?.status ?? ""}`}
    >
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
        <p role="alert" className={styles.problem}>
          <Icon name="info" size={16} />
          <span>{notice}</span>
        </p>
      )}

      {draft.goal && (
        <p className={styles.goal}>
          <span className={styles.goalLabel}>What it does</span>
          {draft.goal}
        </p>
      )}

      {draft.steps.length > 0 && (
        <section aria-labelledby="steps-h" className={styles.section}>
          <h2 id="steps-h" className={styles.h2}>
            Steps
          </h2>
          <Steps steps={draft.steps} />
        </section>
      )}

      {draft.status === "drafting" && (
        <Surface padding="lg" className={styles.card}>
          <p className={styles.working}>
            <Spinner />
            TeachOnce is reading your recording. You don't need to do anything.
          </p>
        </Surface>
      )}

      {draft.status === "needs_answers" && (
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
            />
          </Surface>
        </section>
      )}

      {(draft.status === "ready" || draft.status === "tested") && (
        <section aria-labelledby="try-h" className={styles.section}>
          {draft.status === "tested" && <TrialSummary draft={draft} />}
          {draft.error && (
            <p role="status" className={styles.note}>
              <Icon name="info" size={16} />
              <span>{draft.error.message}</span>
            </p>
          )}
          {(draft.status === "ready" || !trialOk) && (
            <Surface padding="lg" className={styles.card}>
              <h2 id="try-h" className={styles.h2}>
                {draft.status === "ready" ? "Try it" : "Try again"}
              </h2>
              <p className={styles.body}>{TRY_IT_SENTENCE}</p>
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
                Approving saves this workflow as ready. It is not switched on yet.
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
              <span>Approving is only possible after a trial that worked.</span>
            </p>
          )}
        </section>
      )}

      {draft.status === "testing" && (
        <Surface padding="lg" className={styles.card}>
          <p className={styles.working}>
            <Spinner />
            TeachOnce is trying your workflow on your test file. You don't need to do anything.
          </p>
        </Surface>
      )}

      {draft.status === "approved" && (
        <Surface padding="lg" className={styles.card}>
          <p className={styles.body}>
            Your approval is saved. Nothing will run on its own until you switch it on.
          </p>
          <div className={styles.actions}>
            <Button variant="primary" size="lg" onClick={toLibrary}>
              Go to library
            </Button>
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

      {draft.status === "failed" && (
        <Surface padding="lg" className={styles.card}>
          <p className={styles.body}>
            {draft.error?.message || "TeachOnce could not finish. Nothing was switched on."}
          </p>
          <div className={styles.actions}>
            {draft.canRetryTrial === true ? (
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
                {recording && (
                  <Button variant="primary" size="lg" onClick={startAgain}>
                    Start again
                  </Button>
                )}
                <Button size="lg" variant={recording ? "secondary" : "primary"} onClick={toLibrary}>
                  Go to library
                </Button>
              </>
            )}
          </div>
        </Surface>
      )}
    </DraftPage>
  );
}
