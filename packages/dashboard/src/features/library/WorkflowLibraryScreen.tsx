import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { Icon, type Workflow } from "@teachonce/shared";
import {
  Button,
  CreateWorkflowSetup,
  IconButton,
  PhaseTimeline,
  RecentRunRow,
  RunStatus,
  SearchInput,
  TriggerSchedule,
  WorkflowRow,
  type RunState,
  type RunRowState,
} from "@/components/ui";
import { workflows as allWorkflows } from "@/mocks";
import { useFocusTrap } from "@/components/ui/useFocusTrap";
import { EmptyDetailState } from "./EmptyDetailState";
import { SchedulePopover } from "./SchedulePopover";
import { WorkflowActionsMenu } from "./WorkflowActionsMenu";
import styles from "./WorkflowLibraryScreen.module.css";

/*
 * Figma page 05 — Workflow Library · Desktop 56:2.
 *
 * Master pane 59:2 at 780, detail pane 63:47 at 820. Page 02's rule (195:5) is
 * that every element here is an instance of a phase-A component, so the list
 * rows are Workflow Row 45:235, the pills are Run Status 44:145, the schedule
 * is Trigger Schedule 43:170, the lane is Phase Timeline 51:239 and the run
 * history is Recent Run Row 52:236. Nothing on this screen re-implements one.
 */

/** The mocks' workflow statuses mapped onto the Run Status states. */
const RUN_STATE: Record<Workflow["status"], RunState> = {
  running: "running",
  active: "running",
  paused: "stopped",
  stopped: "stopped",
  failed: "failed",
  draft: "draft",
};

/** A run's outcome in the mocks, named for Recent Run Row 52:236's states. */
const RUN_ROW_STATE: Record<Workflow["runs"][number]["outcome"], RunRowState> =
  {
    success: "completed",
    running: "running",
    failed: "failed",
  };

function statusLabel(status: Workflow["status"]): string {
  const map: Record<Workflow["status"], string> = {
    running: "Running",
    active: "Active",
    paused: "Paused",
    stopped: "Stopped",
    failed: "Failed",
    draft: "Draft",
  };
  return map[status];
}

export function WorkflowLibraryScreen() {
  /* Empty Library 161:1701 and Loading 161:1813 are states this screen reaches
     from data it does not have yet — there is no API behind it, and an empty
     mock array would make the populated frame unreachable. `?state=` selects
     them for review, the same way /ui exists to review primitives. */
  const [params, setParams] = useSearchParams();
  const state = params.get("state");
  const loading = state === "loading";
  const workflows = state === "empty" ? [] : allWorkflows;
  const failing = state === "failed";

  const [selectedId, setSelectedId] = useState<string | null>(
    allWorkflows[0].id,
  );
  const [query, setQuery] = useState("");
  /* Create Workflow Empty 173:1693 and Ready 173:1786 are one modal over this
     screen; Ready is simply the same form with both fields filled. */
  const [creating, setCreating] = useState(false);
  /* 195:5 and navigation contract 195:2: "Start creating opens Recorder Ready,
     not a live recording". The extension's content script runs on this page
     and answers a same-origin message; no answer means no extension. */
  const [prepare, setPrepare] = useState<
    "idle" | "waiting" | "ready" | "missing"
  >("idle");
  /* 195:5 "Viewport & layout": from 1024 to 1279 the detail pane becomes an
     overlay drawer. Selecting a row opens it; the Back control already drawn
     in Title Row 63:49 closes it. At 1280 and up this state is simply unused. */
  const [detailOpen, setDetailOpen] = useState(false);

  useEffect(() => {
    if (!detailOpen || creating) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDetailOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [detailOpen, creating]);
  const [draftName, setDraftName] = useState("");
  const [draftGoal, setDraftGoal] = useState("");
  const modalRef = useRef<HTMLDivElement>(null);

  function startCreating() {
    setPrepare("waiting");
    let answered = false;
    const onMessage = (e: MessageEvent) => {
      if (e.source !== window || e.origin !== window.location.origin) return;
      if ((e.data as { type?: string } | null)?.type !== "teachonce:prepared")
        return;
      answered = true;
      window.removeEventListener("message", onMessage);
      setPrepare("ready");
    };
    window.addEventListener("message", onMessage);
    window.postMessage(
      {
        type: "teachonce:prepare",
        name: draftName.trim(),
        goal: draftGoal.trim(),
      },
      window.location.origin,
    );
    window.setTimeout(() => {
      if (answered) return;
      window.removeEventListener("message", onMessage);
      setPrepare("missing");
    }, 1200);
  }
  useFocusTrap(modalRef, creating);

  useEffect(() => {
    if (!creating) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setCreating(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [creating]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return workflows;
    return workflows.filter(
      (w) =>
        w.name.toLowerCase().includes(q) ||
        w.description.toLowerCase().includes(q),
    );
  }, [query, workflows]);

  const found =
    filtered.find((w) => w.id === selectedId) ?? filtered[0] ?? null;
  /* Run Failed 156:1620 is the same workflow after a bad run, not a different
     one, so the switch marks the selected workflow rather than swapping data. */
  const selected: Workflow | null =
    found && failing ? { ...found, status: "failed" } : found;
  const searching = query.trim().length > 0;

  return (
    <div className={styles.screen} data-loading={loading || undefined}>
      {/* Master Pane 59:2 */}
      <section className={styles.master}>
        {/* Intro 59:3 */}
        <div className={styles.intro}>
          <p className={styles.eyebrow}>WORKFLOW LIBRARY</p>
          <h1 className={styles.title}>Workflows</h1>
          <p className={styles.subtitle}>
            Your taught automations, ready to run.
          </p>
        </div>

        {/* Search and Create 59:7 */}
        <div className={styles.searchRow}>
          <SearchInput
            placeholder="Search workflows"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className={styles.search}
          />
          <Button
            variant="primary"
            icon="plus"
            onClick={() => setCreating(true)}
          >
            New workflow
          </Button>
        </div>

        {/* Workflow List 60:8 */}
        <div className={styles.list}>
          <div className={styles.listHead}>
            <h2 className={styles.listTitle}>All workflows</h2>
            {/* Count 60:11 counts workflows, 161:1780 counts results. The word
                follows whether a search is narrowing the list. */}
            <span className={styles.listCount}>
              {filtered.length}{" "}
              {searching
                ? filtered.length === 1
                  ? "result"
                  : "results"
                : filtered.length === 1
                  ? "workflow"
                  : "workflows"}
            </span>
            <span className={styles.spacer} />
            {/* Legend 60:13. Figma draws it as one text run of two dots and two
                words; the dots are what the legend is for, so they are real
                marks rather than characters in a string. Hidden in 161:1722 and
                161:1778 — with no rows, it explains nothing. */}
            {filtered.length > 0 && (
              <span className={styles.legend}>
                <span className={styles.legendItem}>
                  <span
                    className={styles.legendDot}
                    data-state="running"
                    aria-hidden="true"
                  />
                  Running
                </span>
                <span className={styles.legendItem}>
                  <span
                    className={styles.legendDot}
                    data-state="stopped"
                    aria-hidden="true"
                  />
                  Stopped
                </span>
              </span>
            )}
          </div>

          {filtered.map((w) => (
            <WorkflowRow
              key={w.id}
              title={w.name}
              description={w.description}
              icon={w.icon}
              state={RUN_STATE[w.status]}
              triggerLabel={w.triggerLabel}
              lastRunLabel={w.lastRunLabel}
              successRate={w.successRate}
              selected={w.id === selectedId}
              disabled={w.status === "draft"}
              onClick={() => {
                setSelectedId(w.id);
                setDetailOpen(true);
              }}
            />
          ))}

          {/* List helper 60:60. Hidden outright in Empty Library 161:1729 —
              there is nothing to select and the detail pane already says so. */}
          {searching && filtered.length === 0 ? (
            <p className={styles.helper}>
              No workflows match “{query}”. Try a different name or clear the
              search.
            </p>
          ) : filtered.length > 0 ? (
            <p className={styles.helper}>
              Select a workflow to inspect phases, test with sample data, or
              manage its schedule.
            </p>
          ) : null}
        </div>
      </section>

      {/* Detail Pane 63:47 */}
      {selected ? (
        <WorkflowDetail
          workflow={selected}
          open={detailOpen}
          onBack={() => setDetailOpen(false)}
        />
      ) : searching ? (
        /* Search Empty 163:1915 */
        <section className={styles.detailEmpty}>
          <EmptyDetailState
            title="No workflow selected"
            description="Clear the search to browse your taught workflows."
            actionLabel="Clear search"
            onAction={() => setQuery("")}
          />
        </section>
      ) : (
        /* Empty Library 163:1909 */
        <section className={styles.detailEmpty}>
          <EmptyDetailState
            title="Teach your first workflow"
            description="Record a task once, review its phases, then TeachOnce can run it again."
            actionLabel="New workflow"
            onAction={() => {
              setParams({});
              setCreating(true);
            }}
          />
        </section>
      )}

      {/* Create Workflow 173:1693 / 173:1786 — Modal backdrop 173:1845 with the
          phase-A setup card centred on it. Clicking the backdrop or pressing
          Escape closes; neither frame draws that, and a modal with no exit is a
          trap. */}
      {creating && (
        <div
          ref={modalRef}
          role="dialog"
          aria-modal="true"
          aria-label="Create a new workflow"
          className={styles.modalBackdrop}
          onPointerDown={(e) => {
            if (e.target === e.currentTarget) setCreating(false);
          }}
        >
          {prepare === "ready" || prepare === "missing" ? (
            <div className={styles.prepared} role="status">
              <p className={styles.preparedTitle}>
                {prepare === "ready"
                  ? "Ready to teach"
                  : "TeachOnce Recorder isn't on"}
              </p>
              <p className={styles.preparedText}>
                {prepare === "ready"
                  ? `“${draftName.trim()}” is set up. Open the target page, then press Start on the toolbar.`
                  : "Install or switch on the TeachOnce Recorder extension, then press Start creating again."}
              </p>
              <div className={styles.preparedActions}>
                <Button
                  variant="primary"
                  onClick={() => {
                    setCreating(false);
                    setPrepare("idle");
                  }}
                >
                  {prepare === "ready" ? "Done" : "Close"}
                </Button>
              </div>
            </div>
          ) : (
            <CreateWorkflowSetup
              name={draftName}
              goal={draftGoal}
              onNameChange={setDraftName}
              onGoalChange={setDraftGoal}
              onCancel={() => setCreating(false)}
              onStart={startCreating}
              busy={prepare === "waiting"}
            />
          )}
        </div>
      )}

      {/* Loading veil 163:1921 and Loading status 163:1922 */}
      {loading && (
        <div className={styles.veil} role="status">
          <span className={styles.loadingPill}>
            <span className={styles.spinner} aria-hidden="true" />
            Loading workflows…
          </span>
        </div>
      )}
    </div>
  );
}

function WorkflowDetail({
  workflow,
  open,
  onBack,
}: {
  workflow: Workflow;
  open: boolean;
  onBack: () => void;
}) {
  const [openLayer, setOpenLayer] = useState<"schedule" | "actions" | null>(
    null,
  );
  const [scheduleRow, setScheduleRow] = useState("frequency");
  const done = workflow.steps.every((s) => s.state === "done");
  const failed = workflow.status === "failed";
  const live = workflow.status === "running" || workflow.status === "active";
  /* 156:1669 ends the status line with why the run stopped, not with the step
     it was in the middle of. The reason is the failure's own title, so the two
     cannot drift apart. */
  const detail =
    failed && workflow.failure
      ? workflow.failure.title
      : workflow.currentStepDetail;

  return (
    <section className={styles.detail} data-open={open || undefined}>
      {/* Title Row 63:48 */}
      <header className={styles.titleRow}>
        <IconButton
          icon="chevron-left"
          label="Back to list"
          size="md"
          onClick={onBack}
        />
        <span className={styles.detailIcon}>
          <Icon name={workflow.icon} size={22} />
        </span>
        <span className={styles.identity}>
          <h2 className={styles.detailTitle}>{workflow.name}</h2>
          <p className={styles.detailDescription}>{workflow.description}</p>
        </span>
        <RunStatus
          state={RUN_STATE[workflow.status]}
          label={statusLabel(workflow.status)}
        />
        <span className={styles.anchor}>
          <IconButton
            icon="ellipsis"
            label="Workflow menu"
            size="md"
            aria-expanded={openLayer === "actions"}
            onClick={() =>
              setOpenLayer(openLayer === "actions" ? null : "actions")
            }
          />
          {openLayer === "actions" && (
            <WorkflowActionsMenu
              onClose={() => setOpenLayer(null)}
              onEdit={() => undefined}
              onDuplicate={() => undefined}
              onShare={() => undefined}
              onDelete={() => undefined}
            />
          )}
        </span>
      </header>

      {/* Actions 63:62. The frames disagree about the last control on purpose:
          56:2 (running) draws Stop, 156:1508 (stopped) draws Run, 156:1620
          (failed) draws Retry. Run now is only lit while the workflow is live —
          there is nothing to run "now" on top of a schedule that is switched
          off. */}
      <div className={styles.actions}>
        <Button variant="primary" disabled={!live}>
          Run now
        </Button>
        <Button
          variant="secondary"
          icon="flask"
          /* Navigation contract 195:2: "Test with sample data opens Test Lab in
             a separate dev-environment tab", so the library stays where it was. */
          onClick={() => window.open("/test-lab", "_blank", "noopener")}
        >
          Test with sample data
        </Button>
        <span className={styles.anchor}>
          <TriggerSchedule
            value={workflow.triggerLabel}
            onClick={() =>
              setOpenLayer(openLayer === "schedule" ? null : "schedule")
            }
          />
          {openLayer === "schedule" && (
            <SchedulePopover
              options={[
                { id: "frequency", label: "Frequency", value: "Daily" },
                {
                  id: "time",
                  label: "Time",
                  value: workflow.triggerLabel.split("· ")[1] ?? "09:00",
                },
                { id: "timezone", label: "Timezone", value: "Local time" },
              ]}
              activeId={scheduleRow}
              onActivate={setScheduleRow}
              onCancel={() => setOpenLayer(null)}
              onSave={() => setOpenLayer(null)}
            />
          )}
        </span>
        {failed ? (
          <Button variant="secondary" icon="refresh">
            Retry
          </Button>
        ) : live ? (
          <Button variant="secondary" icon="stop">
            Stop
          </Button>
        ) : (
          <Button variant="secondary" icon="play">
            Run
          </Button>
        )}
      </div>

      {/* Run Failure Banner 160:1568. The frame floats it over the top of the
          timeline; here it sits in the flow above it, so it covers nothing. */}
      {failed && workflow.failure && (
        <div className={styles.failure} role="alert">
          <span className={styles.failureDot} aria-hidden="true" />
          <span className={styles.failureCopy}>
            <span className={styles.failureTitle}>
              {workflow.failure.title}
            </span>
            <span className={styles.failureText}>
              {workflow.failure.description}
            </span>
          </span>
        </div>
      )}

      {/* Selected workflow timeline 63:80 */}
      <div className={styles.timeline}>
        <PhaseTimeline
          phases={workflow.steps.map((step) => ({
            id: step.id,
            step: String(step.index),
            label: step.title,
            supportingText: step.caption,
            state:
              step.state === "done"
                ? "completed"
                : step.state === "current"
                  ? workflow.status === "failed"
                    ? "failed"
                    : "active"
                  : "upcoming",
          }))}
          summary={
            done
              ? `${statusLabel(workflow.status)} · ${workflow.steps.length} of ${workflow.steps.length} phases`
              : `${statusLabel(workflow.status)} · Step ${workflow.currentStepIndex + 1} of ${workflow.steps.length} · ${detail}`
          }
          summaryTone={done ? "success" : "neutral"}
        />
      </div>

      {/* Recent Runs 63:133 */}
      <div className={styles.runsHead}>
        <h3 className={styles.runsTitle}>Recent runs</h3>
        <span className={styles.spacer} />
        <button type="button" className={styles.viewAll}>
          View all
        </button>
      </div>

      <ul className={styles.runs}>
        {workflow.runs.map((run) => (
          <li key={run.id}>
            <RecentRunRow
              state={RUN_ROW_STATE[run.outcome]}
              timestamp={run.startedAt}
              message={run.summary}
              duration={run.duration ?? "—"}
              actionLabel={
                run.outcome === "failed"
                  ? "Open logs"
                  : run.outcome === "running"
                    ? "Watch live"
                    : "View evidence"
              }
            />
          </li>
        ))}
      </ul>
    </section>
  );
}
