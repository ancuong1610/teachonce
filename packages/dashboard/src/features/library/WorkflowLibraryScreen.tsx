import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Link,
  Outlet,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";

import { Icon } from "@teachonce/shared";

import {
  Button,
  CreateWorkflowSetup,
  Making,
  SearchInput,
  StatusPill,
  Surface,
} from "@/components/ui";
import { useFocusTrap } from "@/components/ui/useFocusTrap";
import {
  ApiError,
  decide,
  draftIdForRecording,
  getDraft,
  listDrafts,
  type DraftListItem,
  type DraftStatus,
} from "@/features/drafts/api";
import { ConnectionsSection } from "@/features/drafts/ConnectionsSection";
import { classify, COPY, type Problem } from "@/features/drafts/recordingProblem";
import {
  getSchedule,
  listDraftRuns,
  type RunRecord,
  type ScheduleState,
} from "@/features/drafts/runsApi";
import { usePoll } from "@/features/drafts/usePoll";

import { nextStep } from "./nextStep";

import styles from "./WorkflowLibraryScreen.module.css";

const APP_NAME = { gmail: "Gmail", excel: "Excel", sheets: "Google Sheets" } as const;

const REMOVABLE_STATUSES: ReadonlySet<DraftStatus> = new Set([
  "needs_answers",
  "ready",
  "tested",
  "failed",
]);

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

/* Wide enough to show the list and one workflow side by side. */
const WIDE = "(min-width: 900px)";

const WIDTH_KEY = "teachonce:list-width";
const MIN_WIDTH = 260;
const MAX_WIDTH = 560;
const clampWidth = (w: number) => Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(w)));

/* The list's width and whether it is put away, kept for next time. */
function useListSize() {
  const [width, setWidth] = useState(() =>
    clampWidth(Number(localStorage.getItem(WIDTH_KEY)) || 340),
  );
  const [collapsed, setCollapsed] = useState(false);
  const resize = (next: number) => {
    const w = clampWidth(next);
    setWidth(w);
    localStorage.setItem(WIDTH_KEY, String(w));
  };
  return { width, resize, collapsed, setCollapsed };
}

/* How long a draft the recorder just sent gets to show up in the list. */
const LOOK_FOR_MS = 30_000;

type Lookup = "looking" | "gone" | "gaveUp";

function stepSummary(item: DraftListItem): string {
  const count = item.steps.length;
  if (count === 0) return "";
  const apps = [...new Set(item.steps.map((s) => (s.app ? APP_NAME[s.app] : null)))]
    .filter(Boolean)
    .join(" and ");
  const steps = `${count} ${count === 1 ? "step" : "steps"}`;
  return apps ? `${steps} with ${apps}` : steps;
}

export function WorkflowLibraryScreen() {
  const { draftId: openId } = useParams();
  const { pathname, state } = useLocation();
  const navigate = useNavigate();
  const list = useListSize();
  const onIndex = pathname === "/library";
  const arrivedId = (state as { arrived?: string } | null)?.arrived ?? null;
  /* Set when someone pressed "Go to library", so nothing is reopened for them. */
  const askedForList = Boolean((state as { list?: boolean } | null)?.list);
  /* The recorder opens /library?recording=<id> once a recording has been sent,
     or ?draft=<id> when a draft already exists. */
  const [params, setParams] = useSearchParams();
  const draftParam = params.get("draft")?.trim() || null;
  const recordingParam = draftParam ? null : params.get("recording")?.trim() || null;
  const [problem, setProblem] = useState<Problem | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [lookup, setLookup] = useState<Lookup>("looking");
  const cardRef = useRef<HTMLDivElement>(null);
  const scrolledToRef = useRef<string | null>(null);
  const [items, setItems] = useState<DraftListItem[]>([]);
  const [view, setView] = useState<"loading" | "ready" | "error">("loading");
  const [refreshError, setRefreshError] = useState(false);
  const [query, setQuery] = useState("");
  const [metaById, setMetaById] = useState<Record<string, ApprovedMeta>>({});
  /* Bumped when the open workflow ran or was rescheduled. */
  const [metaTick, setMetaTick] = useState(0);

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

  /* Turn the recording into a draft (once: see api.ts), then treat it like
     any other draft the recorder pointed at. */
  useEffect(() => {
    setProblem(null);
    if (!recordingParam) return;
    let cancelled = false;
    draftIdForRecording(recordingParam)
      .then((id) => {
        if (cancelled) return;
        setParams({ draft: id }, { replace: true });
        void loadList(false);
      })
      .catch((e: unknown) => {
        if (!cancelled) setProblem(classify(e));
      });
    return () => {
      cancelled = true;
    };
  }, [recordingParam, attempt, setParams, loadList]);

  const target = draftParam ? (items.find((i) => i.draftId === draftParam) ?? null) : null;
  const targetId = target?.draftId ?? null;
  const missing = view === "ready" && draftParam !== null && !target;
  const looking = missing && lookup === "looking";

  useEffect(() => setLookup("looking"), [draftParam]);

  /* Not in the list: it may be a moment late, or gone for good. */
  usePoll(looking, () => void loadList(false));
  useEffect(() => {
    if (!looking || !draftParam) return;
    let cancelled = false;
    getDraft(draftParam)
      .then((d) => {
        if (!cancelled && (d.status === "rejected" || d.status === "replaced")) setLookup("gone");
      })
      .catch(() => {
        /* Not there yet, or unreachable: keep looking until the time is up. */
      });
    const timer = window.setTimeout(() => setLookup("gaveUp"), LOOK_FOR_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [looking, draftParam]);

  /* The draft the recorder sent opens beside the list, with its questions. */
  useEffect(() => {
    if (!targetId) return;
    navigate(`/drafts/${encodeURIComponent(targetId)}`, {
      replace: true,
      state: { arrived: targetId },
    });
  }, [targetId, navigate]);

  useEffect(() => {
    const card = cardRef.current;
    if (!arrivedId || !card || scrolledToRef.current === arrivedId) return;
    scrolledToRef.current = arrivedId;
    card.scrollIntoView({ block: "nearest" });
  }, [arrivedId, items]);

  /* Asking for the list brings it back if it was put away. */
  const showList = list.setCollapsed;
  useEffect(() => {
    if (askedForList) showList(false);
  }, [askedForList, showList]);

  /* The open workflow says when it changed, so its row stays true. */
  useEffect(() => {
    const refresh = () => {
      setMetaTick((t) => t + 1);
      void loadList(false);
    };
    window.addEventListener("teachonce:drafts-changed", refresh);
    return () => window.removeEventListener("teachonce:drafts-changed", refresh);
  }, [loadList]);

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
  }, [approvedKey, metaTick]);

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
    setNewName("");
    setNewGoal("");
    setCreating(true);
  }

  const openNew = Boolean((state as { openNew?: boolean } | null)?.openNew);
  useEffect(() => {
    if (!openNew) return;
    openCreateModal();
    navigate(pathname, { replace: true, state: { list: true } });
  }, [openNew]);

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

  /* A row's button opens the workflow and says what it was pressed for. */
  function openFor(id: string, want?: "run" | "schedule") {
    navigate(`/drafts/${encodeURIComponent(id)}`, { state: want ? { want, at: Date.now() } : null });
  }

  async function confirmRemove(item: DraftListItem) {
    setRemovingId(item.draftId);
    setRemoveError(null);
    try {
      await decide(item.draftId, item.revision, "reject");
      setConfirmRemoveId(null);
      await loadList(false);
      if (item.draftId === openId) navigate("/library", { replace: true });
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
        i.draftId === openId ||
        i.goal.toLowerCase().includes(trimmedQuery) ||
        i.steps.some((s) => s.label.toLowerCase().includes(trimmedQuery)),
    );
  }, [items, showSearch, trimmedQuery, openId]);
  const waitingItems = items.filter((i) => nextStep(i.status, i.trialResult?.status).needsYou);
  const waiting = waitingItems.length;

  /* A wide screen never shows an empty right side. */
  const firstId = (waitingItems[0] ?? items[0])?.draftId;
  useEffect(() => {
    if (!onIndex || askedForList || draftParam || recordingParam || view !== "ready" || !firstId) return;
    if (!window.matchMedia(WIDE).matches) return;
    navigate(`/drafts/${encodeURIComponent(firstId)}`, { replace: true });
  }, [onIndex, askedForList, draftParam, recordingParam, view, firstId, navigate]);

  const openStatus = items.find((i) => i.draftId === openId)?.status;
  /* One title per page: the open workflow owns it when there is one. */
  const Title = onIndex ? "h1" : "h2";

  return (
    <div
      className={styles.split}
      data-detail={onIndex ? undefined : ""}
      data-collapsed={list.collapsed ? "" : undefined}
      style={{ ["--list-width" as string]: `${list.width}px` }}
    >
      <div className={styles.page}>
      <div className={styles.column}>
        <header className={styles.header}>
          <div className={styles.headingGroup}>
            <p className={styles.eyebrow}>WORKFLOW LIBRARY</p>
            <Title className={styles.title}>Your workflows</Title>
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
          <p className={styles.loading} role="status">
            <span className={styles.spinner} aria-hidden="true" />
            Loading your workflows…
          </p>
        )}

        {view === "error" && !onIndex && (
          <p role="status" className={styles.notice}>
            <Icon name="info" size={16} />
            <span>The list could not be loaded.</span>
          </p>
        )}

        {view === "error" && onIndex && (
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

        {recordingParam && !problem && (
          <div className={styles.arrival} role="status">
            <div className={styles.arrivalText}>
              <p className={styles.arrivalTitle}>Getting your workflow ready…</p>
              <Making phase="opening" />
            </div>
          </div>
        )}

        {recordingParam && problem && (
          <div className={styles.arrival} role="alert">
            <Icon name="info" size={18} />
            <div className={styles.arrivalText}>
              <p className={styles.arrivalTitle}>{COPY[problem].title}</p>
              <p>{COPY[problem].body}</p>
              <div className={styles.stateActions}>
                {COPY[problem].retry && (
                  <Button variant="primary" onClick={() => setAttempt((n) => n + 1)}>
                    Try again
                  </Button>
                )}
                <Button variant="ghost" onClick={() => setParams({}, { replace: true })}>
                  Dismiss
                </Button>
              </div>
            </div>
          </div>
        )}

        {missing && (
          <div className={styles.arrival} role="status">
            {lookup === "looking" ? (
              <>
                <span className={styles.spinner} aria-hidden="true" />
                <div className={styles.arrivalText}>
                  <p className={styles.arrivalTitle}>Looking for your new workflow…</p>
                  <p>It can take a moment to appear. You don&apos;t need to do anything.</p>
                </div>
              </>
            ) : (
              <>
                <Icon name="info" size={18} />
                <div className={styles.arrivalText}>
                  <p className={styles.arrivalTitle}>
                    {lookup === "gone"
                      ? "That workflow is no longer in your library"
                      : "We can't find that workflow yet"}
                  </p>
                  <p>
                    {lookup === "gone"
                      ? "It was removed or replaced by a newer version."
                      : "It may still be on its way, or it was removed. Your other workflows are fine."}
                  </p>
                  <div className={styles.stateActions}>
                    {lookup === "gone" ? (
                      <Link to={`/drafts/${encodeURIComponent(draftParam)}`} className={styles.secondaryLink}>
                        Open it
                      </Link>
                    ) : (
                      <Button onClick={() => setLookup("looking")}>Check again</Button>
                    )}
                    <Button variant="ghost" onClick={() => setParams({}, { replace: true })}>
                      Dismiss
                    </Button>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        {view === "ready" && items.length === 0 && !looking && !recordingParam && (
          <Surface padding="lg" className={`${styles.stateCard} ${styles.empty}`}>
            <h2 className={styles.stateTitle}>Teach your first task</h2>
            <p className={styles.stateBody}>
              Show TeachOnce a task once and it turns it into a workflow you can reuse.
            </p>
            <ol className={styles.onboardSteps}>
              <li>Press New workflow above.</li>
              <li>Name it and describe what it should do.</li>
              <li>Open the page where you do the task. The TeachOnce toolbar is there.</li>
              <li>Press Record, do the task once, then check and send.</li>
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
          <section className={styles.listSection} aria-labelledby="all-h">
            <div className={styles.listHead}>
              <h2 id="all-h" className={styles.listTitle}>
                All workflows
              </h2>
              <p className={styles.count}>
                {items.length} {items.length === 1 ? "workflow" : "workflows"}
                {waiting > 0 && ` · ${waiting} waiting for you`}
              </p>
            </div>
            <ul className={styles.list} aria-label="Workflows">
              {filtered.map((item) => {
                const next = nextStep(item.status, item.trialResult?.status);
                const arrived = item.draftId === arrivedId;
                const open = item.draftId === openId;
                const title =
                  item.goal.trim() || (item.status === "drafting" ? "New recording" : "Untitled workflow");
                const isChangeWaiting =
                  Boolean(item.replacesDraftId) &&
                  (item.status === "needs_answers" ||
                    item.status === "ready" ||
                    (item.status === "tested" && item.trialResult?.status === "succeeded"));
                const canRemove = REMOVABLE_STATUSES.has(item.status);
                const confirming = confirmRemoveId === item.draftId;
                const removing = removingId === item.draftId;
                const approvedMeta = item.status === "approved" ? metaById[item.draftId] : undefined;
                const showSchedule = Boolean(approvedMeta?.schedule);
                const showLastRun = Boolean(approvedMeta?.lastRunLoaded);
                const summary = stepSummary(item);

                return (
                  <li key={item.draftId}>
                    <div
                      ref={arrived ? cardRef : undefined}
                      className={`${styles.card} ${open ? styles.open : ""}`}
                      aria-labelledby={`wf-${item.draftId}`}
                      role="group"
                    >
                      {arrived && <p className={styles.arrivedTag}>Your new workflow</p>}
                      <h3 id={`wf-${item.draftId}`} className={styles.cardTitle}>
                        <Link
                          to={`/drafts/${encodeURIComponent(item.draftId)}`}
                          aria-current={open ? "page" : undefined}
                          className={styles.cardLink}
                        >
                          {title}
                        </Link>
                      </h3>
                      <div className={styles.chips}>
                        {item.replacesDraftId && item.status !== "approved" && (
                          <StatusPill tone="warning">
                            {isChangeWaiting ? "Change waiting for you" : "Change to a workflow"}
                          </StatusPill>
                        )}
                        <StatusPill tone={next.tone}>{next.label}</StatusPill>
                      </div>
                      {summary && <p className={styles.summary}>{summary}</p>}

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

                      {!confirming && item.status !== "drafting" && item.status !== "testing" && (
                        <div className={styles.cardActions}>
                          <Button
                            variant="secondary"
                            icon="play"
                            aria-label={item.status === "approved" ? `Run ${title}` : `Continue with ${title}`}
                            onClick={() => openFor(item.draftId, item.status === "approved" ? "run" : undefined)}
                          >
                            {item.status === "approved" ? "Run" : "Continue"}
                          </Button>
                          {item.status === "approved" && (
                            <Button
                              variant="ghost"
                              icon="clock"
                              aria-label={`Set a daily time for ${title}`}
                              onClick={() => openFor(item.draftId, "schedule")}
                            >
                              Set time
                            </Button>
                          )}
                        </div>
                      )}

                      {confirming ? (
                        <div className={styles.confirmBox} role="region" aria-label={`Remove ${title}`}>
                          <p className={styles.confirmText}>Remove “{title}” from your library?</p>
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
                        open &&
                        canRemove && (
                          <div className={styles.cardActions}>
                            <Button
                              variant="ghost"
                              className={styles.remove}
                              aria-label={`Remove ${title}`}
                              onClick={() => {
                                setRemoveError(null);
                                setConfirmRemoveId(item.draftId);
                              }}
                            >
                              Remove
                            </Button>
                          </div>
                        )
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        )}

        {/* An approved workflow shows the accounts in its own details. */}
        {view === "ready" && openStatus !== "approved" && <ConnectionsSection />}
      </div>
      </div>

      {list.collapsed ? (
        <button
          type="button"
          className={styles.openList}
          aria-label="Show your workflows"
          onClick={() => list.setCollapsed(false)}
        >
          <Icon name="chevron-right" size={16} />
        </button>
      ) : (
        <div className={styles.divider}>
          <div
            className={styles.dragger}
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize the workflow list"
            aria-valuenow={list.width}
            aria-valuemin={MIN_WIDTH}
            aria-valuemax={MAX_WIDTH}
            tabIndex={0}
            onPointerDown={(e) => {
              e.preventDefault();
              e.currentTarget.setPointerCapture(e.pointerId);
            }}
            onPointerMove={(e) => {
              if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
              list.resize(e.clientX - e.currentTarget.parentElement!.parentElement!.getBoundingClientRect().left);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") list.resize(list.width - 16);
              if (e.key === "ArrowRight") list.resize(list.width + 16);
            }}
          />
          <button
            type="button"
            className={styles.closeList}
            aria-label="Hide your workflows"
            onClick={() => list.setCollapsed(true)}
          >
            <Icon name="chevron-left" size={16} />
          </button>
        </div>
      )}

      <div className={styles.detail} data-pane="detail">
        <Outlet />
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
                  ? "All set"
                  : "Recorder extension isn't turned on"}
              </h2>
              <p className={styles.preparedText}>
                {prepare === "ready"
                  ? "All set. Open the page where you do the task: the TeachOnce toolbar is there. Press Record and do the task once."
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
