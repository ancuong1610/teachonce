import { useCallback, useEffect, useRef, useState } from "react";

import { Icon } from "@teachonce/shared";

import { Button, Surface } from "@/components/ui";

import { needsTurnOn, refusalText } from "./activation";
import { ApiError } from "./api";
import { Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import { runNotes, skippedCount } from "./runNotes";
import { acknowledgeRun, getRun, startRun, type RunRecord } from "./runsApi";
import { usePoll } from "./usePoll";

const RUN_SENTENCE_EXCEL =
  "This adds rows to your Excel file, marks the emails as handled and sends you a summary email.";
const RUN_SENTENCE_SHEETS =
  "This adds rows to your Google Sheet, marks the emails as handled and sends you a summary email.";

function formatCounts(run: RunRecord): string {
  if (!run.counts) return "Run finished.";
  if (run.counts.found === 0) return "Run finished: no new invoices.";
  const { written } = run.counts;
  const emailWord = written === 1 ? "email" : "emails";
  const parts = [`${written} ${emailWord} added`];
  const skipped = skippedCount(run);
  if (skipped > 0) parts.push(`${skipped} skipped`);
  return `Run finished: ${parts.join(", ")}.`;
}

export interface RunItSectionProps {
  /** Set when Run was pressed elsewhere: ask to confirm right away. */
  ask?: number;
  onAsked?: () => void;
  draftId: string;
  revision: number;
  spreadsheetApp?: "excel" | "sheets";
  activeRunId?: string | null;
  needsReviewRun?: RunRecord | null;
  onRunStarted?: () => void;
  onRunFinished?: () => void;
  onRunAcknowledged?: () => void;
  onConflict?: () => void;
  /** The server wants the owner to check and turn the workflow on. */
  onRefused?: (code: string, app: string | null) => void;
}

export function RunItSection({
  draftId,
  revision,
  spreadsheetApp = "excel",
  activeRunId = null,
  needsReviewRun = null,
  onRunStarted,
  onRunFinished,
  onRunAcknowledged,
  onConflict,
  onRefused,
  ask,
  onAsked,
}: RunItSectionProps) {
  const [hidden, setHidden] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [runId, setRunId] = useState<string | null>(activeRunId);
  const [running, setRunning] = useState(Boolean(activeRunId));
  const [submitting, setSubmitting] = useState(false);
  const [acknowledging, setAcknowledging] = useState(false);
  const [reviewRun, setReviewRun] = useState<RunRecord | null>(needsReviewRun);
  const [ackError, setAckError] = useState<string | null>(null);
  const [lostContact, setLostContact] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [resultNote, setResultNote] = useState<{
    kind: "ok" | "error";
    text: string;
    notes?: string[];
  } | null>(null);

  const busyRef = useRef(false);
  const ackBusyRef = useRef(false);
  const finishedRunIdsRef = useRef<Set<string>>(new Set());
  const acknowledgedRunIdsRef = useRef<Set<string>>(new Set());
  const actionsRef = useRef<HTMLDivElement | null>(null);
  const confirmRef = useRef<HTMLDivElement | null>(null);
  const currentDraftRef = useRef(draftId);
  currentDraftRef.current = draftId;

  useEffect(() => {
    setHidden(false);
    setConfirming(false);
    finishedRunIdsRef.current = new Set();
    acknowledgedRunIdsRef.current = new Set();
    setRunId(activeRunId);
    setRunning(Boolean(activeRunId));
    setSubmitting(false);
    setAcknowledging(false);
    setReviewRun(needsReviewRun);
    setAckError(null);
    setLostContact(false);
    setProblem(null);
    setResultNote(null);
    busyRef.current = false;
    ackBusyRef.current = false;
  }, [draftId]);

  useEffect(() => {
    if (activeRunId && !runId && !finishedRunIdsRef.current.has(activeRunId)) {
      setRunId(activeRunId);
      setRunning(true);
    }
  }, [activeRunId, runId]);

  useEffect(() => {
    if (needsReviewRun && !acknowledgedRunIdsRef.current.has(needsReviewRun.runId)) {
      setReviewRun((prev) => (prev?.runId === needsReviewRun.runId ? prev : needsReviewRun));
    }
  }, [needsReviewRun]);

  useEffect(() => {
    if (confirming) {
      requestAnimationFrame(() =>
        confirmRef.current?.querySelector<HTMLButtonElement>('button[data-cancel="true"]')?.focus(),
      );
    }
  }, [confirming]);

  const pollRun = useCallback(async () => {
    if (!runId) return;
    const id = draftId;
    try {
      const data = await getRun(runId);
      if (currentDraftRef.current !== id) return;
      setLostContact(false);
      if (data.status === "running") return;
      finishedRunIdsRef.current.add(runId);
      setRunning(false);
      setRunId(null);
      if (data.status === "succeeded") {
        setResultNote({ kind: "ok", text: formatCounts(data), notes: runNotes(data) });
      } else if (data.error?.code === "run_outcome_unknown") {
        setReviewRun(data);
        setAckError(null);
        setResultNote(null);
      } else {
        setResultNote({
          kind: "error",
          text: data.error?.message || "The run could not finish.",
        });
      }
      onRunFinished?.();
    } catch (e) {
      if (currentDraftRef.current !== id) return;
      if (e instanceof ApiError && e.kind === "http" && e.status === 404) {
        finishedRunIdsRef.current.add(runId);
        setRunning(false);
        setRunId(null);
        setHidden(true);
        return;
      }
      setLostContact(true);
    }
  }, [draftId, runId, onRunFinished]);

  const pollTick = useCallback(() => {
    void pollRun();
  }, [pollRun]);

  usePoll(running && runId !== null, pollTick);

  /* The confirmation still stands between the click and a real run. */
  useEffect(() => {
    if (!ask) return;
    onAsked?.();
    if (running) return;
    setConfirming(true);
    actionsRef.current?.scrollIntoView?.({ block: "center" });
    confirmRef.current?.scrollIntoView?.({ block: "center" });
  }, [ask]);

  /* A run that is already going leaves nothing to confirm. */
  useEffect(() => {
    if (running) setConfirming(false);
  }, [running]);

  if (hidden) return null;

  const effectiveReviewRun =
    reviewRun && !acknowledgedRunIdsRef.current.has(reviewRun.runId) ? reviewRun : null;

  const openConfirm = () => {
    if (running || submitting || busyRef.current || effectiveReviewRun) return;
    setProblem(null);
    setResultNote(null);
    setConfirming(true);
  };

  const handleAcknowledge = async () => {
    if (!effectiveReviewRun || ackBusyRef.current) return;
    const id = draftId;
    const targetRunId = effectiveReviewRun.runId;
    ackBusyRef.current = true;
    setAcknowledging(true);
    setAckError(null);
    try {
      await acknowledgeRun(targetRunId);
      if (currentDraftRef.current !== id) return;
      acknowledgedRunIdsRef.current.add(targetRunId);
      setReviewRun(null);
      setProblem(null);
      setResultNote(null);
      onRunAcknowledged?.();
    } catch (e) {
      if (currentDraftRef.current !== id) return;
      if (e instanceof ApiError && e.kind === "http" && e.status === 409) {
        setAckError("TeachOnce is still making sure the last run has stopped. Try again in a few minutes.");
      } else {
        setAckError("Could not confirm right now. Please try again in a moment.");
      }
    } finally {
      ackBusyRef.current = false;
      setAcknowledging(false);
    }
  };

  const cancelConfirm = () => {
    setConfirming(false);
    requestAnimationFrame(() =>
      actionsRef.current?.querySelector<HTMLButtonElement>("button")?.focus(),
    );
  };

  const confirmRun = async () => {
    if (busyRef.current || running) return;
    const id = draftId;
    busyRef.current = true;
    setSubmitting(true);
    setProblem(null);
    setResultNote(null);
    try {
      const res = await startRun(id, revision);
      if (currentDraftRef.current !== id) return;
      setConfirming(false);
      if (res.status === "running") {
        setRunId(res.runId);
        setRunning(true);
        onRunStarted?.();
      } else {
        setRunning(false);
        setRunId(null);
        setResultNote({
          kind: res.status === "succeeded" ? "ok" : "error",
          text: res.status === "succeeded" ? "Run finished." : "The run could not finish.",
        });
        onRunFinished?.();
      }
    } catch (e) {
      if (currentDraftRef.current !== id) return;
      setConfirming(false);
      if (e instanceof ApiError && e.kind === "http" && e.status === 404) {
        setHidden(true);
        return;
      }
      if (e instanceof ApiError && e.code && needsTurnOn(e.code) && onRefused) {
        onRefused(e.code, e.app);
      } else if (e instanceof ApiError && e.kind === "http" && e.status === 409) {
        onConflict?.();
        setProblem(
          refusalText(e.code) ??
            "This workflow changed or a run is already going. Please check it and try again.",
        );
      } else if (e instanceof ApiError && e.kind === "http" && e.status === 503) {
        setProblem(
          e.code === "run_not_configured"
            ? "Running is not set up on TeachOnce yet. Nothing was run."
            : "TeachOnce cannot reach its storage right now. Please try again in a moment.",
        );
      } else if (e instanceof ApiError && e.kind === "network") {
        setProblem(
          "TeachOnce isn't responding, so we can't tell if the run started. Check your connection and try again.",
        );
      } else {
        setProblem("Something went wrong on our side. Nothing was run. Please try again in a moment.");
      }
    } finally {
      busyRef.current = false;
      setSubmitting(false);
    }
  };

  return (
    <section aria-labelledby="run-it-h" className={styles.section}>
      <h2 id="run-it-h" className={styles.h2}>
        Run it
      </h2>
      <Surface padding="lg" className={styles.card}>
        <p className={styles.body}>
          {spreadsheetApp === "sheets" ? RUN_SENTENCE_SHEETS : RUN_SENTENCE_EXCEL}
        </p>
        {problem && (
          <p role="alert" className={styles.problem}>
            <Icon name="info" size={16} />
            <span>{problem}</span>
          </p>
        )}
        {lostContact && running && (
          <p role="status" className={styles.note}>
            <Icon name="info" size={16} />
            <span>We lost contact with TeachOnce while checking this run. We keep trying.</span>
          </p>
        )}
        {resultNote && (
          <p
            role={resultNote.kind === "error" ? "alert" : "status"}
            className={resultNote.kind === "error" ? styles.problem : styles.note}
          >
            <Icon name={resultNote.kind === "error" ? "info" : "check-circle"} size={16} />
            <span className={styles.stepBody}>
              <span>{resultNote.text}</span>
              {resultNote.notes?.map((note) => (
                <span key={note} className={styles.reason}>
                  {note}
                </span>
              ))}
            </span>
          </p>
        )}
        {effectiveReviewRun && (
          <div role="alert" className={styles.problem}>
            <Icon name="info" size={16} />
            <div>
              <p>{effectiveReviewRun.error?.message || "We could not tell if this run finished."}</p>
              <p>Rows may already be in your file. Please check it first.</p>
            </div>
          </div>
        )}
        {effectiveReviewRun && ackError && (
          <p role="alert" className={styles.problem}>
            <Icon name="info" size={16} />
            <span>{ackError}</span>
          </p>
        )}
        {running && (
          <p role="status" className={styles.working}>
            <Spinner />
            Running your workflow now. You don't need to do anything.
          </p>
        )}
        {effectiveReviewRun ? (
          <div className={styles.actions}>
            <Button
              type="button"
              variant="primary"
              size="lg"
              disabled={acknowledging}
              onClick={() => void handleAcknowledge()}
            >
              {acknowledging ? "Checking..." : "I checked my file, allow the next run"}
            </Button>
          </div>
        ) : confirming ? (
          <div
            ref={confirmRef}
            role="group"
            aria-label="Confirm run"
            className={styles.inlineConfirm}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                cancelConfirm();
              }
            }}
          >
            <p className={styles.confirmText}>Run now for real?</p>
            <div className={styles.actions}>
              <Button
                type="button"
                variant="primary"
                size="lg"
                disabled={submitting}
                onClick={() => void confirmRun()}
              >
                {submitting ? "Starting..." : "Yes, run it"}
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="lg"
                data-cancel="true"
                disabled={submitting}
                onClick={cancelConfirm}
              >
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <div ref={actionsRef} className={styles.actions}>
            <Button
              type="button"
              variant="primary"
              size="lg"
              icon="play"
              disabled={running || submitting}
              onClick={openConfirm}
            >
              {running ? "Running..." : "Run now"}
            </Button>
          </div>
        )}
      </Surface>
    </section>
  );
}
