import { useMemo, useState } from "react";

import { Icon, type Workflow } from "@teachonce/shared";
import {
  Button,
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
import { workflows } from "@/mocks";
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
  const [selectedId, setSelectedId] = useState(workflows[0].id);
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return workflows;
    return workflows.filter(
      (w) =>
        w.name.toLowerCase().includes(q) ||
        w.description.toLowerCase().includes(q),
    );
  }, [query]);

  const selected = workflows.find((w) => w.id === selectedId) ?? workflows[0];

  return (
    <div className={styles.screen}>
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
          <Button variant="primary" icon="plus">
            New workflow
          </Button>
        </div>

        {/* Workflow List 60:8 */}
        <div className={styles.list}>
          <div className={styles.listHead}>
            <h2 className={styles.listTitle}>All workflows</h2>
            <span className={styles.listCount}>
              {filtered.length}{" "}
              {filtered.length === 1 ? "workflow" : "workflows"}
            </span>
            <span className={styles.spacer} />
            {/* Legend 60:13. Figma draws it as one text run of two dots and two
                words; the dots are what the legend is for, so they are real
                marks rather than characters in a string. */}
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
              onClick={() => setSelectedId(w.id)}
            />
          ))}

          {filtered.length === 0 ? (
            <p className={styles.helper}>No workflows match “{query}”.</p>
          ) : (
            /* List helper 60:60 */
            <p className={styles.helper}>
              Select a workflow to inspect phases, test with sample data, or
              manage its schedule.
            </p>
          )}
        </div>
      </section>

      {/* Detail Pane 63:47 */}
      <WorkflowDetail workflow={selected} />
    </div>
  );
}

function WorkflowDetail({ workflow }: { workflow: Workflow }) {
  const done = workflow.steps.every((s) => s.state === "done");

  return (
    <section className={styles.detail}>
      {/* Title Row 63:48 */}
      <header className={styles.titleRow}>
        <IconButton icon="chevron-left" label="Back to list" size="md" />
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
        <IconButton icon="ellipsis" label="Workflow menu" size="md" />
      </header>

      {/* Actions 63:62 */}
      <div className={styles.actions}>
        <Button variant="primary">Run now</Button>
        <Button variant="secondary" icon="flask">
          Test with sample data
        </Button>
        <TriggerSchedule value={workflow.triggerLabel} />
        <Button variant="secondary" icon="stop">
          Stop
        </Button>
      </div>

      {/* Live Status 63:77. The frame shows this line and the timeline's own
          summary 35px apart, both reading "Running · Step 2 of 4 · Opening
          invite form". Built as drawn and raised in docs/handover.md rather
          than silently dropping one. */}
      <p className={styles.live}>
        <span
          className={styles.liveDot}
          data-state={RUN_STATE[workflow.status]}
          aria-hidden="true"
        />
        {statusLabel(workflow.status)} · Step {workflow.currentStepIndex + 1} of{" "}
        {workflow.steps.length} · {workflow.currentStepDetail}
      </p>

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
              : `${statusLabel(workflow.status)} · Step ${workflow.currentStepIndex + 1} of ${workflow.steps.length} · ${workflow.currentStepDetail}`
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
