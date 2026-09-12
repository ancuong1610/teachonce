import { useMemo, useState } from "react";

import { Icon, type Workflow } from "@teachonce/shared";
import { Button, IconButton, PhaseTimeline, SearchInput, StatusPill } from "@/components/ui";
import { workflows } from "@/mocks";
import styles from "./WorkflowLibraryScreen.module.css";

export function WorkflowLibraryScreen() {
  const [selectedId, setSelectedId] = useState(workflows[0].id);
  const [query, setQuery] = useState("");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return workflows;
    return workflows.filter(
      (w) => w.name.toLowerCase().includes(q) || w.description.toLowerCase().includes(q),
    );
  }, [query]);

  const selected = workflows.find((w) => w.id === selectedId) ?? workflows[0];

  return (
    <div className={styles.screen}>
      {/* ---------------- left: the library ---------------- */}
      <section className={styles.list}>
        <p className={styles.eyebrow}>Workflow library</p>
        <h1 className={styles.title}>Workflows</h1>
        <p className={styles.subtitle}>Your taught automations, ready to run.</p>

        <div className={styles.listActions}>
          <SearchInput
            placeholder="Search workflows"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <Button variant="primary" icon="plus">
            New workflow
          </Button>
        </div>

        <div className={styles.table} role="table">
          <div className={styles.headRow} role="row">
            <span role="columnheader">Workflow</span>
            <span role="columnheader">Trigger</span>
            <span role="columnheader">Last run</span>
            <span role="columnheader">Success</span>
          </div>

          {filtered.map((w) => (
            <button
              key={w.id}
              type="button"
              role="row"
              className={`${styles.row} ${w.id === selectedId ? styles.rowActive : ""}`}
              onClick={() => setSelectedId(w.id)}
              aria-pressed={w.id === selectedId}
            >
              <span className={styles.cellMain} role="cell">
                <span className={styles.rowIcon}>
                  <Icon name={w.icon} size={17} />
                </span>
                <span className={styles.rowText}>
                  <span className={styles.rowName}>{w.name}</span>
                  <span className={styles.rowDesc}>{w.description}</span>
                  <StatusPill status={w.status} subtle>
                    {statusLabel(w.status)}
                  </StatusPill>
                </span>
              </span>
              <span className={styles.cell} role="cell">
                {w.triggerLabel}
              </span>
              <span className={styles.cell} role="cell">
                {w.lastRunLabel}
              </span>
              <span className={styles.cellSuccess} role="cell">
                {w.successRate}%
              </span>
            </button>
          ))}

          {filtered.length === 0 && (
            <p className={styles.empty}>No workflows match “{query}”.</p>
          )}
        </div>
      </section>

      {/* ---------------- right: the detail ---------------- */}
      <WorkflowDetail workflow={selected} />
    </div>
  );
}

function WorkflowDetail({ workflow }: { workflow: Workflow }) {
  return (
    <section className={styles.detail}>
      <header className={styles.detailHead}>
        <IconButton icon="chevron-left" label="Back to list" size="sm" />
        <span className={styles.detailIcon}>
          <Icon name={workflow.icon} size={18} />
        </span>
        <h2 className={styles.detailTitle}>{workflow.name}</h2>
        <StatusPill status={workflow.status} subtle>
          {statusLabel(workflow.status)}
        </StatusPill>
        <IconButton icon="ellipsis" label="Workflow menu" className={styles.detailMenu} size="sm" />
      </header>

      {/* Ref 04 has no primary "Run now" — testing is the emphasised action. */}
      <div className={styles.detailActions}>
        <Button icon="flask" size="sm">
          Test with sample data
        </Button>
        <Button icon="clock" size="sm">
          {workflow.triggerLabel}
        </Button>
        <Button icon="stop" size="sm">
          Stop
        </Button>
      </div>

      {/* Phase Timeline 51:239 carries its own summary line, which said the
          same thing the separate progress line above it used to. One of them
          had to go, and the frame keeps the summary inside the card. */}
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
          workflow.steps.every((s) => s.state === "done")
            ? `${statusLabel(workflow.status)} · ${workflow.steps.length} of ${workflow.steps.length} phases`
            : `${statusLabel(workflow.status)} · Step ${workflow.currentStepIndex + 1} of ${workflow.steps.length} · ${workflow.currentStepDetail}`
        }
        summaryTone={workflow.steps.every((s) => s.state === "done") ? "success" : "neutral"}
      />

      <div className={styles.runs}>
        <h3 className={styles.runsTitle}>Recent runs</h3>
        <ul className={styles.runList}>
          {workflow.runs.map((run) => (
            <li key={run.id} className={styles.run}>
              <span className={`${styles.runIcon} ${styles[`run_${run.outcome}`]}`} aria-hidden="true">
                <Icon name={run.outcome === "failed" ? "info" : "check-circle"} size={16} />
              </span>
              <span className={styles.runTime}>{run.startedAt}</span>
              <span className={styles.runSummary}>{run.summary}</span>
              {run.duration && <span className={styles.runDuration}>{run.duration}</span>}
              {run.hasEvidence && (
                <a className={styles.runEvidence} href="#evidence">
                  View evidence <Icon name="external-link" size={14} />
                </a>
              )}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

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
