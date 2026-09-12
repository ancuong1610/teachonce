import { useState } from "react";

import { Icon } from "@teachonce/shared";
import { Link } from "react-router-dom";
import { Button, IconButton, SelectField, StatusPill, TextAreaField, TextField } from "@/components/ui";
import { testLabSession } from "@/mocks";
import { SandboxBrowser } from "./SandboxBrowser";
import styles from "./TestLabScreen.module.css";

const KIND_ICON: Record<string, "browser" | "cursor" | "pencil" | "send"> = {
  "Browser action": "browser",
  "Click action": "cursor",
  "Form input": "pencil",
  "Submit action": "send",
};

const ACTIVITY_ICON = {
  success: "check-circle",
  progress: "record",
  info: "info",
} as const;

export function TestLabScreen() {
  const session = testLabSession;
  const [data, setData] = useState(session.sampleData);
  const [improve, setImprove] = useState("");
  const [tab, setTab] = useState<"activity" | "console">("activity");

  const set = (k: keyof typeof data) => (v: string) => setData((d) => ({ ...d, [k]: v }));
  const allPassed = session.checkedCount >= session.steps.length;

  return (
    <div className={styles.screen}>
      <header className={styles.header}>
        <span className={styles.brand}>
          <span className={styles.brandMark} aria-hidden="true" />
          TeachOnce
        </span>
        <span className={styles.headDivider} aria-hidden="true" />
        <nav className={styles.crumb} aria-label="Breadcrumb">
          <Link to="/library" className={styles.crumbLink}>
            Workflows
          </Link>
          <span className={styles.slash}>/</span>
          <Link to="/library" className={styles.crumbLink}>
            {session.workflowName}
          </Link>
          <span className={styles.slash}>/</span>
          <span className={styles.crumbChip}>Test Lab</span>
        </nav>
        <span className={styles.envPill}>
          <span className={styles.envDot} aria-hidden="true" />
          Isolated environment {session.connected ? "ready" : "offline"}
        </span>
        <Link to="/library" className={styles.exit}>
          Exit test
        </Link>
        <IconButton icon="shield-check" label="Security details" size="sm" />
      </header>

        <div className={styles.grid}>
          {/* ---- left: test steps ---- */}
          <aside className={styles.steps}>
            <div className={styles.colHead}>
              <h3 className={styles.colTitle}>Test Lab</h3>
              <span className={styles.passPill}>
                {session.checkedCount}/{session.steps.length} passed
              </span>
            </div>
            <p className={styles.groupLabel}>Isolated environment</p>

            <ol className={styles.stepList}>
              {session.steps.map((step) => (
                <li key={step.id} className={styles.step} data-state={step.state}>
                  <span className={styles.stepTile}>
                    <Icon name={KIND_ICON[step.kind] ?? "browser"} size={16} />
                  </span>
                  <span className={styles.stepText}>
                    <span className={styles.stepTitle}>{step.title}</span>
                    <span className={styles.stepKind}>{step.kind}</span>
                  </span>
                  <span className={styles.stepMark} aria-hidden="true">
                    {step.state === "passed" && <Icon name="check-circle" size={16} />}
                    {step.state === "current" && <span className={styles.stepDot} />}
                  </span>
                </li>
              ))}
            </ol>

            <div className={styles.leftFoot}>
              <span className={styles.leftFootItem}>
                <Icon name="info" size={15} /> Settings
              </span>
              <span className={styles.leftFootItem}>
                <Icon name="shield-check" size={15} /> Support
              </span>
            </div>
          </aside>

          {/* ---- middle: isolated browser ---- */}
          <section className={styles.viewport}>
            <div className={styles.viewportHead}>
              <span className={styles.viewportTitle}>Browser sandbox</span>
              <StatusPill tone={session.connected ? "success" : "stopped"} subtle>
                {session.connected ? "Ready" : "Offline"}
              </StatusPill>
              <button type="button" className={styles.reset}>
                <Icon name="refresh" size={15} /> Reset
              </button>
            </div>
            <SandboxBrowser url={session.sandboxUrl} />
          </section>

          {/* ---- right: sample data + lock ---- */}
          <aside className={styles.inspector}>
            <div className={styles.card}>
              <div className={styles.cardHead}>
                <span className={styles.cardTitle}>Sample data</span>
                <Icon name="shield-check" size={16} className={styles.cardIcon} />
              </div>
              <p className={styles.cardSub}>Used when this step runs</p>
              <div className={styles.fields}>
                <TextField label="Name" value={data.name} onChange={(e) => set("name")(e.target.value)} />
                <TextField
                  label="Email"
                  type="email"
                  value={data.email}
                  onChange={(e) => set("email")(e.target.value)}
                />
                <SelectField label="Role" value={data.role} onChange={(e) => set("role")(e.target.value)}>
                  {session.roleOptions.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </SelectField>
                <SelectField
                  label="Workspace"
                  value={data.workspace}
                  onChange={(e) => set("workspace")(e.target.value)}
                >
                  {session.workspaceOptions.map((w) => (
                    <option key={w} value={w}>
                      {w}
                    </option>
                  ))}
                </SelectField>
                <TextField
                  label="Credential"
                  /* display-only: a real type="password" makes Chrome offer to
                     save a credential that does not exist */
                  type="text"
                  name="credential-display"
                  autoComplete="off"
                  value="••••••••••••"
                  readOnly
                  disabled
                  hint={
                    <>
                      <Icon name="lock" size={12} /> Managed by the credential vault — never
                      shown to the agent.
                    </>
                  }
                />
              </div>
              <Button variant="primary" block>
                Apply to this step
              </Button>
            </div>

            <div className={styles.card}>
              <p className={styles.lockLead}>
                Locks the tested steps and sample-data mapping so the workflow can be
                activated.
              </p>
              <Button icon="lock" block disabled={!allPassed}>
                Lock workflow
              </Button>
              {!allPassed && (
                <p className={styles.lockNote}>
                  Complete all {session.steps.length} steps to lock this workflow.
                </p>
              )}
            </div>
          </aside>
        </div>

        {/* ---- bottom: activity / console + improve ---- */}
        <div className={styles.bottom}>
          <section className={styles.activity}>
            <div className={styles.tabs} role="tablist">
              <button
                role="tab"
                aria-selected={tab === "activity"}
                className={`${styles.tab} ${tab === "activity" ? styles.tabActive : ""}`}
                onClick={() => setTab("activity")}
              >
                Activity
              </button>
              <button
                role="tab"
                aria-selected={tab === "console"}
                className={`${styles.tab} ${tab === "console" ? styles.tabActive : ""}`}
                onClick={() => setTab("console")}
              >
                Console
              </button>
            </div>

            {tab === "activity" ? (
              <ul className={styles.activityList}>
                {session.activity.map((entry) => (
                  <li key={entry.id} className={styles.entry}>
                    <span
                      className={`${styles.entryIcon} ${styles[`lvl_${entry.level}`]}`}
                      aria-hidden="true"
                    >
                      <Icon name={ACTIVITY_ICON[entry.level]} size={14} />
                    </span>
                    <span className={styles.entryTime}>{entry.time}</span>
                    <span className={styles.entryTitle}>{entry.title}</span>
                    <span className={styles.entryDetail}>{entry.detail}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <pre className={styles.console}>{session.consoleLines.join("\n")}</pre>
            )}
          </section>

          <section className={styles.improve}>
            <div className={styles.cardHead}>
              <span className={styles.cardTitle}>Improve this workflow</span>
              <Icon name="sparkle" size={16} className={styles.cardIcon} />
            </div>
            <TextAreaField
              aria-label="Describe what should change"
              placeholder="Describe what should change…"
              value={improve}
              maxLength={500}
              onChange={(e) => setImprove(e.target.value)}
            />
            <div className={styles.improveActions}>
              <Button>Add notes</Button>
              <Button icon="refresh">Re-generate</Button>
            </div>
          </section>
        </div>

    </div>
  );
}
