import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { Icon } from "@teachonce/shared";

import {
  Button,
  CreateWorkflowSetup,
  SearchInput,
  StatusPill,
  Surface,
  type BadgeTone,
} from "@/components/ui";
import { useFocusTrap } from "@/components/ui/useFocusTrap";
import {
  ApiError,
  decide,
  listDrafts,
  type DraftListItem,
  type DraftStatus,
} from "@/features/drafts/api";
import {
  getSchedule,
  listDraftRuns,
  type RunRecord,
  type ScheduleState,
} from "@/features/drafts/runsApi";
import { usePoll } from "@/features/drafts/usePoll";

import styles from "./WorkflowLibraryScreen.module.css";

const REMOVABLE_STATUSES: ReadonlySet<DraftStatus> = new Set([
  "needs_answers",
  "ready",
  "tested",
  "failed",
]);

interface StateMeta {
  label: string;
  tone: BadgeTone;
  action: string;
}

function stateFor(item: DraftListItem): StateMeta {
  switch (item.status) {
    case "drafting":
      return { label: "Being prepared", tone: "neutral", action: "Open" };
    case "needs_answers":
      return { label: "Needs your answers", tone: "warning", action: "Answer questions" };
    case "ready":
      return { label: "Ready to try", tone: "neutral", action: "Try it" };
    case "testing":
      return { label: "Trying it out", tone: "neutral", action: "Open" };
    case "tested":
      return item.trialResult?.status === "succeeded"
        ? { label: "Waiting for your OK", tone: "success", action: "Open" }
        : { label: "Needs attention", tone: "stopped", action: "Open" };
    case "approved":
      return { label: "Ready to use", tone: "success", action: "Open" };
    default:
      return { label: "Needs attention", tone: "stopped", action: "Open" };
  }
}

function isSameLocalDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function formatRunWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  const timeText = new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
  if (isSameLocalDay(date, now)) return `Today at ${timeText}`;
  if (isSameLocalDay(date, yesterday)) return `Yesterday at ${timeText}`;
  const dayText = new Intl.DateTimeFormat(undefined, {
    day: "numeric",
    month: "short",
  }).format(date);
  return `${dayText} at ${timeText}`;
}

function formatLastRun(run: RunRecord | null): string {
  if (!run) return "Never run";
  const when = formatRunWhen(run.startedAt);
  const outcome =
    run.status === "succeeded"
      ? "succeeded"
      : run.status === "failed"
        ? "failed"
        : "running now";
  return when ? `${when} — ${outcome}` : outcome;
}

function formatSchedule(schedule: ScheduleState): string {
  if (!schedule.enabled) return "Runs only when you start it";
  const browserTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const tz = schedule.timezone?.trim();
  if (tz && browserTz && tz !== browserTz) {
    return `Every day at ${schedule.time} (${tz})`;
  }
  return `Every day at ${schedule.time}`;
}

interface ApprovedMeta {
  schedule?: ScheduleState | null;
  lastRun?: RunRecord | null;
  lastRunLoaded?: boolean;
}

export function WorkflowLibraryScreen() {
  const [items, setItems] = useState<DraftListItem[]>([]);
  const [view, setView] = useState<"loading" | "ready" | "error">("loading");
  const [refreshError, setRefreshError] = useState(false);
  const [query, setQuery] = useState("");
  const [metaById, setMetaById] = useState<Record<string, ApprovedMeta>>({});

  const [confirmRemoveId, setConfirmRemoveId] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);

  const [creating, setCreating] = useState(false);
  const [prepare, setPrepare] = useState<"idle" | "waiting" | "ready" | "missing">("idle");
  const [newName, setNewName] = useState("");
  const [newGoal, setNewGoal] = useState("");
  const modalRef = useRef<HTMLDivElement>(null);
  const preparedRef = useRef<HTMLDivElement>(null);
  const prepareListenerRef = useRef<((e: MessageEvent) => void) | null>(null);
  const prepareTimerRef = useRef<number | null>(null);

  const mountedRef = useRef(true);
  const hasLoadedRef = useRef(false);
  const loadSeqRef = useRef(0);

  const clearPrepare = useCallback(() => {
    if (prepareListenerRef.current) {
      window.removeEventListener("message", prepareListenerRef.current);
      prepareListenerRef.current = null;
    }
    if (prepareTimerRef.current !== null) {
      window.clearTimeout(prepareTimerRef.current);
      prepareTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearPrepare();
    };
  }, [clearPrepare]);

  const loadList = useCallback(async (showSpinner = false) => {
    const seq = ++loadSeqRef.current;
    if (showSpinner) {
      setView("loading");
      setRefreshError(false);
    }
    try {
      const data = await listDrafts();
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      hasLoadedRef.current = true;
      setItems(Array.isArray(data) ? data : []);
      setView("ready");
      setRefreshError(false);
    } catch {
      if (!mountedRef.current || seq !== loadSeqRef.current) return;
      if (showSpinner || !hasLoadedRef.current) {
        setView("error");
      } else {
        setRefreshError(true);
      }
    }
  }, []);

  useEffect(() => {
    void loadList(true);
  }, [loadList]);

  const hasActive = useMemo(
    () => items.some((i) => i.status === "drafting" || i.status === "testing"),
    [items],
  );
  usePoll(view === "ready" && hasActive, () => void loadList(false));

  const approvedKey = useMemo(
    () =>
      items
        .filter((i) => i.status === "approved")
        .map((i) => `${i.draftId}:${i.revision}`)
        .sort()
        .join(","),
    [items],
  );

  useEffect(() => {
    if (!approvedKey) {
      setMetaById({});
      return;
    }
    const approvedIds = items.filter((i) => i.status === "approved").map((i) => i.draftId);
    let cancelled = false;

    for (const id of approvedIds) {
      void getSchedule(id)
        .then((schedule) => {
          if (cancelled) return;
          setMetaById((prev) => ({ ...prev, [id]: { ...prev[id], schedule } }));
        })
        .catch(() => {
          /* Omit schedule line on failure; never invent values. */
        });

      void listDraftRuns(id, 1)
        .then((runs) => {
          if (cancelled) return;
          const lastRun = Array.isArray(runs) && runs.length > 0 ? runs[0] : null;
          setMetaById((prev) => ({
            ...prev,
            [id]: { ...prev[id], lastRun, lastRunLoaded: true },
          }));
        })
        .catch(() => {
          /* Omit last-run line on failure; never invent values. */
        });
    }

    return () => {
      cancelled = true;
    };
  }, [approvedKey]);

  useFocusTrap(modalRef, creating);

  useEffect(() => {
    if (creating && (prepare === "ready" || prepare === "missing")) {
      preparedRef.current?.focus();
    }
  }, [creating, prepare]);

  useEffect(() => {
    if (!creating) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeCreateModal();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [creating]);

  function openCreateModal() {
    clearPrepare();
    setPrepare("idle");
    setCreating(true);
  }

  function closeCreateModal() {
    clearPrepare();
    setCreating(false);
    setPrepare("idle");
  }

  function startCreating() {
    clearPrepare();
    setPrepare("waiting");
    const onMessage = (e: MessageEvent) => {
      if (e.source !== window || e.origin !== window.location.origin) return;
      if ((e.data as { type?: string } | null)?.type !== "teachonce:prepared") return;
      clearPrepare();
      setPrepare("ready");
    };
    prepareListenerRef.current = onMessage;
    window.addEventListener("message", onMessage);
    window.postMessage(
      {
        type: "teachonce:prepare",
        name: newName.trim(),
        goal: newGoal.trim(),
      },
      window.location.origin,
    );
    prepareTimerRef.current = window.setTimeout(() => {
      clearPrepare();
      setPrepare("missing");
    }, 1200);
  }

  async function confirmRemove(item: DraftListItem) {
    setRemovingId(item.draftId);
    setRemoveError(null);
    try {
      await decide(item.draftId, item.revision, "reject");
      setConfirmRemoveId(null);
      await loadList(false);
    } catch (err) {
      const changed = err instanceof ApiError && err.status === 409;
      setRemoveError(
        changed
          ? "This workflow changed in the meantime, so nothing was removed. The list is now up to date."
          : "We couldn't remove that workflow right now. Please try again.",
      );
      if (changed) {
        setConfirmRemoveId(null);
        await loadList(false);
      }
    } finally {
      if (mountedRef.current) setRemovingId(null);
    }
  }

  const showSearch = items.length > 5;
  const trimmedQuery = query.trim().toLowerCase();
  const filtered = useMemo(() => {
    if (!showSearch || !trimmedQuery) return items;
    return items.filter(
      (i) =>
        i.goal.toLowerCase().includes(trimmedQuery) ||
        i.steps.some((s) => s.label.toLowerCase().includes(trimmedQuery)),
    );
  }, [items, showSearch, trimmedQuery]);

  return (
    <div className={styles.page}>
      <div className={styles.column}>
        <header className={styles.header}>
          <div className={styles.headingGroup}>
            <p className={styles.eyebrow}>WORKFLOW LIBRARY</p>
            <h1 className={styles.title}>Your workflows</h1>
            <p className={styles.subtitle}>
              Tasks you taught TeachOnce, ready to finish, try, or run.
            </p>
          </div>
          <Button variant="primary" icon="plus" onClick={openCreateModal}>
            New workflow
          </Button>
        </header>

        {view === "ready" && showSearch && (
          <div className={styles.searchRow}>
            <SearchInput
              placeholder="Search your workflows"
              aria-label="Search your workflows"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className={styles.search}
            />
          </div>
        )}

        {view === "ready" && refreshError && (
          <p role="status" className={styles.notice}>
            <Icon name="info" size={16} />
            <span>Couldn&apos;t refresh your workflows. Showing the last list we loaded.</span>
          </p>
        )}

        {removeError && (
          <p role="alert" className={styles.alert}>
            <Icon name="info" size={16} />
            <span>{removeError}</span>
          </p>
        )}

        {view === "loading" && (
          <Surface padding="lg" className={styles.stateCard}>
            <p className={styles.working} role="status">
              <span className={styles.spinner} aria-hidden="true" />
              Loading your workflows…
            </p>
          </Surface>
        )}

        {view === "error" && (
          <Surface padding="lg" className={styles.stateCard}>
            <h2 className={styles.stateTitle}>TeachOnce isn&apos;t responding</h2>
            <p className={styles.stateBody}>
              Your workflows are safe. Check that TeachOnce is running, then try again.
            </p>
            <div className={styles.stateActions}>
              <Button variant="primary" onClick={() => void loadList(true)}>
                Try again
              </Button>
            </div>
          </Surface>
        )}

        {view === "ready" && items.length === 0 && (
          <Surface padding="lg" className={styles.stateCard}>
            <h2 className={styles.stateTitle}>Teach your first task</h2>
            <p className={styles.stateBody}>
              Show TeachOnce a task once and it turns it into a workflow you can reuse.
            </p>
            <ol className={styles.onboardSteps}>
              <li>Press New workflow above.</li>
              <li>Name it and describe what it should do.</li>
              <li>
                Press Start on the recorder toolbar and do the task once. TeachOnce shows the
                steps back to you.
              </li>
            </ol>
            <div className={styles.stateActions}>
              <Button variant="primary" icon="plus" onClick={openCreateModal}>
                New workflow
              </Button>
            </div>
          </Surface>
        )}

        {view === "ready" && items.length > 0 && filtered.length === 0 && (
          <Surface padding="lg" className={styles.stateCard}>
            <h2 className={styles.stateTitle}>No matching workflows</h2>
            <p className={styles.stateBody}>
              Nothing matches “{query.trim()}”. Try another word or clear the search.
            </p>
            <div className={styles.stateActions}>
              <Button variant="secondary" onClick={() => setQuery("")}>
                Clear search
              </Button>
            </div>
          </Surface>
        )}

        {view === "ready" && filtered.length > 0 && (
          <ul className={styles.list} aria-label="Workflows">
            {filtered.map((item) => {
              const meta = stateFor(item);
              const title = item.goal.trim() || "Untitled workflow";
              const isChangeWaiting =
                Boolean(item.replacesDraftId) &&
                (item.status === "needs_answers" ||
                  item.status === "ready" ||
                  (item.status === "tested" && item.trialResult?.status === "succeeded"));
              const canRemove = REMOVABLE_STATUSES.has(item.status);
              const confirming = confirmRemoveId === item.draftId;
              const removing = removingId === item.draftId;
              const approvedMeta = item.status === "approved" ? metaById[item.draftId] : undefined;
              const showSchedule = approvedMeta?.schedule !== undefined && approvedMeta.schedule !== null;
              const showLastRun = Boolean(approvedMeta?.lastRunLoaded);

              return (
                <li key={item.draftId}>
                  <Surface padding="lg" className={styles.card}>
                    <div className={styles.cardHead}>
                      <h2 className={styles.cardTitle}>{title}</h2>
                      <div className={styles.chips}>
                        {item.replacesDraftId && item.status !== "approved" && (
                          <StatusPill tone="warning">
                            {isChangeWaiting ? "Change waiting for you" : "Change to a workflow"}
                          </StatusPill>
                        )}
                        <StatusPill tone={meta.tone}>{meta.label}</StatusPill>
                      </div>
                    </div>

                    {item.steps.length > 0 && (
                      <ol className={styles.steps}>
                        {item.steps.map((step, idx) => (
                          <li key={step.id} className={styles.step}>
                            <span className={styles.stepIndex} aria-hidden="true">
                              {idx + 1}.
                            </span>
                            <span>{step.label}</span>
                          </li>
                        ))}
                      </ol>
                    )}

                    {(showSchedule || showLastRun) && (
                      <dl className={styles.metaList}>
                        {showSchedule && (
                          <div className={styles.metaRow}>
                            <dt className={styles.metaLabel}>Schedule</dt>
                            <dd className={styles.metaValue}>
                              {formatSchedule(approvedMeta!.schedule!)}
                            </dd>
                          </div>
                        )}
                        {showLastRun && (
                          <div className={styles.metaRow}>
                            <dt className={styles.metaLabel}>Last run</dt>
                            <dd className={styles.metaValue}>
                              {formatLastRun(approvedMeta!.lastRun ?? null)}
                            </dd>
                          </div>
                        )}
                      </dl>
                    )}

                    {confirming ? (
                      <div className={styles.confirmBox} role="region" aria-label={`Remove ${title}`}>
                        <p className={styles.confirmText}>
                          Remove “{title}” from your library?
                        </p>
                        <div className={styles.confirmActions}>
                          <Button
                            variant="primary"
                            aria-label={`Yes, remove ${title}`}
                            disabled={removing}
                            onClick={() => void confirmRemove(item)}
                          >
                            {removing ? "Removing…" : "Yes, remove"}
                          </Button>
                          <Button
                            variant="secondary"
                            aria-label={`Cancel removing ${title}`}
                            disabled={removing}
                            onClick={() => setConfirmRemoveId(null)}
                          >
                            Cancel
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <div className={styles.cardActions}>
                        <Link
                          to={`/drafts/${encodeURIComponent(item.draftId)}`}
                          aria-label={`${meta.action} ${title}`}
                          className={styles.primaryLink}
                        >
                          {meta.action}
                        </Link>
                        {canRemove && (
                          <Button
                            variant="ghost"
                            aria-label={`Remove ${title}`}
                            onClick={() => {
                              setRemoveError(null);
                              setConfirmRemoveId(item.draftId);
                            }}
                          >
                            Remove
                          </Button>
                        )}
                      </div>
                    )}
                  </Surface>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {creating && (
        <div
          ref={modalRef}
          role="dialog"
          aria-modal="true"
          aria-label="Create a new workflow"
          className={styles.modalBackdrop}
          onPointerDown={(e) => {
            if (e.target === e.currentTarget) closeCreateModal();
          }}
        >
          {prepare === "ready" || prepare === "missing" ? (
            <div ref={preparedRef} tabIndex={-1} className={styles.prepared} role="status">
              <h2 className={styles.preparedTitle}>
                {prepare === "ready"
                  ? "Ready to record"
                  : "Recorder extension isn't turned on"}
              </h2>
              <p className={styles.preparedText}>
                {prepare === "ready"
                  ? `“${newName.trim()}” is ready. Open the website where you do this task, press Start on the recorder toolbar, and do the task once. When you finish, TeachOnce will show the steps back to you here.`
                  : "Turn on or install the TeachOnce Recorder extension in Chrome, then press New workflow and try again."}
              </p>
              <div className={styles.preparedActions}>
                <Button variant="primary" onClick={closeCreateModal}>
                  {prepare === "ready" ? "Got it" : "Close"}
                </Button>
              </div>
            </div>
          ) : (
            <CreateWorkflowSetup
              name={newName}
              goal={newGoal}
              onNameChange={setNewName}
              onGoalChange={setNewGoal}
              onCancel={closeCreateModal}
              onStart={startCreating}
              busy={prepare === "waiting"}
            />
          )}
        </div>
      )}
    </div>
  );
}
