import { useCallback, useEffect, useRef, useState } from "react";

import { Icon } from "@teachonce/shared";

import { Button, Surface } from "@/components/ui";

import { ApiError } from "./api";
import { Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import { runNotes, skippedCount } from "./runNotes";
import { listDraftRuns, type RunRecord } from "./runsApi";

const MAX_RUNS = 10;

function isSameLocalDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function formatRunWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const now = new Date();
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  const timeText = new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);

  if (isSameLocalDay(date, now)) return `Today ${timeText}`;
  if (isSameLocalDay(date, yesterday)) return `Yesterday ${timeText}`;
  const dayText = new Intl.DateTimeFormat(undefined, {
    day: "numeric",
    month: "short",
  }).format(date);
  return `${dayText} ${timeText}`;
}

function formatRunLine(run: RunRecord): string {
  const when = formatRunWhen(run.startedAt);
  if (run.status === "running") return `${when}, Running...`;
  if (run.status === "failed") {
    return `${when}, ${run.error?.message || "The run did not finish."}`;
  }
  if (!run.counts) return `${when}, Finished`;
  const emailWord = run.counts.written === 1 ? "email" : "emails";
  const parts = [`${run.counts.written} ${emailWord} added`];
  const skipped = skippedCount(run);
  if (skipped > 0) parts.push(`${skipped} skipped`);
  return `${when}, ${parts.join(", ")}`;
}

type ViewState = "loading" | "ready" | "error" | "hidden";

export interface LastRunsSectionProps {
  draftId: string;
  refreshKey: number;
  onActiveRun?: (runId: string | null) => void;
  onNeedsReview?: (run: RunRecord | null) => void;
}

export function LastRunsSection({
  draftId,
  refreshKey,
  onActiveRun,
  onNeedsReview,
}: LastRunsSectionProps) {
  const [view, setView] = useState<ViewState>("loading");
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [error, setError] = useState<string | null>(null);
  const currentDraftRef = useRef(draftId);
  currentDraftRef.current = draftId;

  const load = useCallback(async () => {
    const id = draftId;
    setError(null);
    try {
      const data = await listDraftRuns(id, MAX_RUNS);
      if (currentDraftRef.current !== id) return;
      const list = Array.isArray(data) ? data.slice(0, MAX_RUNS) : [];
      setRuns(list);
      const active = list.find((r) => r.status === "running") ?? null;
      onActiveRun?.(active ? active.runId : null);
      const review = list.find((r) => r.needsReview === true) ?? null;
      onNeedsReview?.(review);
      setView("ready");
    } catch (e) {
      if (currentDraftRef.current !== id) return;
      if (e instanceof ApiError && e.kind === "http" && e.status === 404) {
        setView("hidden");
        return;
      }
      setError("Could not load past runs right now.");
      setView("error");
    }
  }, [draftId, onActiveRun]);

  useEffect(() => {
    setView((prev) => (prev === "ready" ? "ready" : "loading"));
    void load();
  }, [load, refreshKey]);

  if (view === "hidden") return null;

  return (
    <section aria-labelledby="last-runs-h" className={styles.section}>
      <h2 id="last-runs-h" className={styles.h2}>
        Last runs
      </h2>
      <Surface padding="lg" className={styles.card}>
        {view === "loading" && (
          <p className={styles.working}>
            <Spinner />
            Just a moment.
          </p>
        )}
        {view === "error" && (
          <>
            <p role="alert" className={styles.problem}>
              <Icon name="info" size={16} />
              <span>{error}</span>
            </p>
            <div className={styles.actions}>
              <Button
                type="button"
                variant="secondary"
                size="md"
                onClick={() => {
                  setView("loading");
                  void load();
                }}
              >
                Try again
              </Button>
            </div>
          </>
        )}
        {view === "ready" && runs.length === 0 && (
          <p className={styles.body}>No runs yet.</p>
        )}
        {view === "ready" && runs.length > 0 && (
          <ul className={styles.results} role="list">
            {runs.map((run) => {
              const icon =
                run.status === "succeeded"
                  ? "check-circle"
                  : run.status === "failed"
                    ? "close"
                    : "clock";
              return (
                <li key={run.runId} className={styles.result} data-status={run.status}>
                  <Icon name={icon} size={18} />
                  <span className={styles.stepBody}>
                    <span className={styles.stepLabel}>{formatRunLine(run)}</span>
                    {runNotes(run).map((note) => (
                      <span key={note} className={styles.reason}>
                        {note}
                      </span>
                    ))}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </Surface>
    </section>
  );
}
