import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { Icon } from "@teachonce/shared";
import {
  Button,
  TestStepRow,
  TextAreaField,
  type TestStepState,
} from "@/components/ui";
import styles from "./TestLabScreen.module.css";

/*
 * Figma page 05 — Test Lab. Dev Environment 76:210 · Running Step 190:1669 ·
 * Step Passed 190:1832 · Step Failed 190:2006 · Ready to Lock 190:2177 ·
 * Sample Data Edited 191:1787 · Step Re-generated 191:1954 · Workflow Locked
 * 191:2122.
 *
 * The eight frames are one lifecycle, not eight screens, so this is a state
 * machine driven by the buttons the frames draw: Run step → Running → Failed →
 * Re-generate → Re-test → Passed → Run next step → All passed → Lock → Locked,
 * plus editing the sample data. Every frame is reached by clicking.
 *
 * The sandbox is simulated: step 2 fails on its first run so the repair path
 * exists, which is the story 190:2006 and 191:1954 tell. No network, no
 * production data — 195:5 "Test data is sandbox-only".
 */

type StepRun =
  "pending" | "active" | "running" | "passed" | "failed" | "regenerated";

interface LabStep {
  id: string;
  step: string;
  title: string;
  kind: string;
  run: StepRun;
}

type LogState =
  "Ready" | "Passed" | "Failed" | "Running" | "Current" | "Updated";

interface LogEntry {
  id: number;
  t: string;
  message: string;
  state: LogState;
}

const RUNNING: Record<string, string> = {
  s2: "Opening invite form",
  s3: "Entering member details",
  s4: "Submitting invitation",
};

const PASSED: Record<string, string> = {
  s2: "Invite form opened successfully",
  s3: "Member details entered",
  s4: "Invitation submitted in sandbox",
};

const INITIAL_STEPS: LabStep[] = [
  {
    id: "s1",
    step: "1",
    title: "Open member list",
    kind: "Browser action",
    run: "passed",
  },
  {
    id: "s2",
    step: "2",
    title: "Open invite form",
    kind: "Click action",
    run: "active",
  },
  {
    id: "s3",
    step: "3",
    title: "Enter member details",
    kind: "Form input",
    run: "pending",
  },
  {
    id: "s4",
    step: "4",
    title: "Send invitation",
    kind: "Submit action",
    run: "pending",
  },
];

const INITIAL_CONTEXT =
  "Member name: Anna Demo\nRole: Test user\nEmail: anna.demo@example.test";

/** Simulated run time; long enough for Running 190:1669 to be seen. */
const RUN_MS = 1200;

function clock(s: number): string {
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

/**
 * Detected variables 79:241. Figma shows the email as "example.test": only the
 * domain leaves the field, so the chip never displays a full address.
 */
function detectVariables(context: string): string[] {
  return context
    .split("\n")
    .map((line) => line.match(/^\s*([^:]+):\s*(.+)$/))
    .filter((m): m is RegExpMatchArray => Boolean(m))
    .map(([, rawKey, rawValue]) => {
      const key = rawKey
        .trim()
        .toLowerCase()
        .replace(/^member\s+/, "")
        .replace(/\s+/g, "_");
      const value =
        key === "email"
          ? (rawValue.split("@")[1] ?? "").trim()
          : rawValue.trim();
      return `member_${key} · ${value}`;
    });
}

function rowState(run: StepRun): TestStepState {
  if (run === "passed") return "passed";
  if (run === "failed") return "failed";
  if (run === "pending") return "pending";
  return "active";
}

export function TestLabScreen() {
  const [steps, setSteps] = useState<LabStep[]>(INITIAL_STEPS);
  const [context, setContext] = useState(INITIAL_CONTEXT);
  const [savedContext, setSavedContext] = useState(INITIAL_CONTEXT);
  const [note, setNote] = useState("");
  const [locked, setLocked] = useState(false);
  const [justPassed, setJustPassed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [elapsed, setElapsed] = useState(18);
  /* Log entries written from a timer callback would otherwise read the elapsed
     value captured when the run started, stamping a result with the time it
     was requested. The ref always holds the current second. */
  const elapsedRef = useRef(18);
  elapsedRef.current = elapsed;
  const failedOnce = useRef(false);
  const logId = useRef(10);
  const [log, setLog] = useState<LogEntry[]>([
    { id: 1, t: "00:00", message: "Sandbox initialized", state: "Ready" },
    { id: 2, t: "00:03", message: "Opened member directory", state: "Passed" },
    {
      id: 3,
      t: "00:08",
      message: "Located “Add member” target",
      state: "Passed",
    },
    {
      id: 4,
      t: "00:18",
      message: "Waiting to run Open invite form",
      state: "Current",
    },
  ]);

  useEffect(() => {
    if (locked) return;
    const id = window.setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [locked]);

  const currentIndex = steps.findIndex((s) => s.run !== "passed");
  const current = currentIndex >= 0 ? steps[currentIndex] : null;
  const allPassed = currentIndex === -1;
  const passedCount = steps.filter((s) => s.run === "passed").length;
  const dirty = context !== savedContext;
  const running = current?.run === "running";
  const failed = current?.run === "failed";
  const regenerated = current?.run === "regenerated";
  const variables = useMemo(() => detectVariables(context), [context]);

  /* Top bar pill, preview status and the primary action, read off the eight frames. */
  const status = locked
    ? { pill: "Workflow locked", tone: "ink", preview: "Locked" }
    : running
      ? { pill: "Running step", tone: "violet", preview: "Running" }
      : failed
        ? { pill: "Step needs attention", tone: "red", preview: "Failed" }
        : regenerated
          ? {
              pill: "Step re-generated",
              tone: "green",
              preview: "Ready to re-test",
            }
          : dirty
            ? {
                pill: "Unsaved sample data",
                tone: "violet",
                preview: "Editing",
              }
            : allPassed
              ? {
                  pill: "All tests passed",
                  tone: "green",
                  preview: "Validated",
                }
              : justPassed
                ? { pill: "Step passed", tone: "green", preview: "Passed" }
                : { pill: "Sandbox ready", tone: "green", preview: "Ready" };

  const primaryLabel = running
    ? "Running…"
    : regenerated
      ? "Re-test step"
      : dirty
        ? "Run with changes"
        : justPassed && !allPassed
          ? "Run next step"
          : "Run step";

  const pushLog = (message: string, state: LogState, replaceLast = false) =>
    setLog((l) => {
      const entry = {
        id: ++logId.current,
        t: clock(elapsedRef.current),
        message,
        state,
      };
      return replaceLast ? [...l.slice(0, -1), entry] : [...l, entry];
    });

  const setRun = (id: string, run: StepRun) =>
    setSteps((all) => all.map((s) => (s.id === id ? { ...s, run } : s)));

  function runStep() {
    if (!current || locked || running) return;
    if (dirty) setSavedContext(context);
    const id = current.id;
    setJustPassed(false);
    setRun(id, "running");
    pushLog(
      RUNNING[id] ?? `Running ${current.title}`,
      "Running",
      log.at(-1)?.state === "Current",
    );

    window.setTimeout(() => {
      if (id === "s2" && !failedOnce.current) {
        failedOnce.current = true;
        setRun(id, "failed");
        pushLog("Couldn’t find the “Add member” target", "Failed", true);
        return;
      }
      setSteps((all) => {
        const next = all.map((s) =>
          s.id === id ? { ...s, run: "passed" as const } : s,
        );
        const upcoming = next.findIndex((s) => s.run === "pending");
        if (upcoming >= 0)
          next[upcoming] = { ...next[upcoming], run: "active" };
        return next;
      });
      pushLog(PASSED[id] ?? `${current.title} passed`, "Passed", true);
      setJustPassed(true);
    }, RUN_MS);
  }

  function regenerate() {
    if (!current || !failed || locked) return;
    setRun(current.id, "regenerated");
    pushLog("Step updated: target changed to “Invite member”", "Updated");
  }

  function lock() {
    if (!allPassed || locked) return;
    setLocked(true);
    pushLog("Workflow locked · tested version frozen", "Ready");
  }

  /* 195:5 "Lock remains unavailable until every step passes". 76:210 draws the
     button lit at 1/4; the failure and re-generate frames draw it unavailable.
     The checklist wins, so it is unavailable until the last step passes. */
  const lockRow = locked
    ? {
        title: "Workflow locked",
        helper: "This tested version is ready to run.",
        label: "Locked",
      }
    : failed
      ? {
          title: "Resolve before locking",
          helper: "Re-test the repaired step first.",
          label: "Lock unavailable",
        }
      : regenerated
        ? {
            title: "Re-test required",
            helper: "Run the repaired step to validate it.",
            label: "Lock unavailable",
          }
        : allPassed
          ? {
              title: "Ready to lock",
              helper: `All ${steps.length} steps passed in the sandbox.`,
              label: "Lock workflow",
            }
          : {
              title: "Ready to lock?",
              helper: "Pass every step to freeze the tested version.",
              label: "Lock workflow",
            };

  const correction = failed
    ? {
        title: "Fix this step",
        desc: "Describe what changed, then re-generate only this step.",
      }
    : regenerated
      ? {
          title: "Review the generated fix",
          desc: "The selected step changed only. Re-test it before locking.",
        }
      : {
          title: "Adjust this workflow",
          desc: "Add a note, then re-generate only the selected step.",
        };

  const inputStep = current?.step ?? steps[steps.length - 1].step;
  const sandboxPath = Number(inputStep) >= 3 ? "/people/invite" : "/people";

  return (
    <div className={styles.screen} data-drawer={drawerOpen || undefined}>
      {/* Test Lab / Top Bar 76:211 */}
      <header className={styles.topBar}>
        <Link
          to="/library"
          className={styles.back}
          aria-label="Back to workflow"
        >
          <Icon name="chevron-left" size={18} />
        </Link>
        <div className={styles.titleBlock}>
          <h1 className={styles.title}>Test Lab</h1>
          <p className={styles.subtitle}>
            Add sample data, inspect each step, and validate before locking this
            workflow.
          </p>
        </div>
        <button
          type="button"
          className={styles.drawerToggle}
          aria-expanded={drawerOpen}
          onClick={() => setDrawerOpen((o) => !o)}
        >
          Test data
        </button>
        <span
          className={styles.statusPill}
          data-tone={status.tone}
          role="status"
        >
          <span className={styles.statusDot} aria-hidden="true" />
          {status.pill}
        </span>
      </header>

      {/* Test Lab / Step Rail 76:222 */}
      <aside className={styles.rail}>
        <p className={styles.eyebrow}>HAPPY PATH</p>
        <div className={styles.railHead}>
          <h2 className={styles.railTitle}>Test steps</h2>
          <span className={styles.progress}>
            {passedCount} / {steps.length}
          </span>
        </div>
        <ol className={styles.stepList}>
          {steps.map((s) => (
            <li key={s.id}>
              <TestStepRow
                step={s.step}
                title={s.title}
                actionType={s.kind}
                state={rowState(s.run)}
              />
            </li>
          ))}
        </ol>
        {/* Credential context 77:242 — a name, never a secret. */}
        <div className={styles.credential}>
          <span className={styles.credentialLabel}>CREDENTIAL</span>
          <span className={styles.credentialValue}>Sandbox team account</span>
          <span className={styles.credentialHelper}>
            Never uses production credentials.
          </span>
        </div>
      </aside>

      {/* Isolated Browser State 78:232 */}
      <section className={styles.browser}>
        <div className={styles.panelHead}>
          <div>
            <p className={styles.eyebrow}>ISOLATED PREVIEW</p>
            <h2 className={styles.panelTitle}>Browser state</h2>
          </div>
          <span className={styles.previewPill}>
            <span
              className={styles.previewDot}
              data-tone={status.tone}
              aria-hidden="true"
            />
            {status.preview}
          </span>
        </div>
        {/* Sandbox Browser 78:240 — a picture of the sandboxed page. */}
        <div className={styles.sandbox} aria-label="Sandboxed page preview">
          <div className={styles.sandboxBar}>
            <span className={styles.sandboxDots} aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span className={styles.sandboxUrl}>
              sandbox.company.test{sandboxPath}
            </span>
          </div>
          <div className={styles.sandboxBody}>
            <nav className={styles.sandboxNav} aria-hidden="true">
              <strong>Orbit</strong>
              <span>Overview</span>
              <span data-active>People</span>
              <span>Projects</span>
            </nav>
            <div className={styles.sandboxMain}>
              <div className={styles.sandboxHead}>
                <div>
                  <p className={styles.sandboxTitle}>Member directory</p>
                  <p className={styles.sandboxSub}>People</p>
                </div>
                <span className={styles.sandboxTarget}>+ Add member</span>
              </div>
              <table className={styles.sandboxTable}>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Role</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>Sarah Chen</td>
                    <td>Admin</td>
                    <td>Active</td>
                  </tr>
                  <tr>
                    <td>Mike Ross</td>
                    <td>Editor</td>
                    <td>Active</td>
                  </tr>
                  <tr>
                    <td>Anna Demo</td>
                    <td>Test user</td>
                    <td>Sandbox</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      {/* Sample Data Panel 79:231 */}
      <section className={styles.data}>
        <p className={styles.eyebrow}>STEP {inputStep} INPUT</p>
        <h2 className={styles.panelTitle}>Test data</h2>
        <p className={styles.panelDesc}>
          Provide safe sample values for this phase before running it.
        </p>
        <TextAreaField
          label="Context for this step"
          hint="Sandbox-only values. Production data is never required."
          value={context}
          readOnly={locked}
          onChange={(e) => setContext(e.target.value)}
        />
        <div className={styles.variables}>
          <p className={styles.variablesLabel}>DETECTED VARIABLES</p>
          {variables.map((v) => (
            <span key={v} className={styles.variable}>
              {v}
            </span>
          ))}
        </div>
        <div className={styles.dataActions}>
          <Button
            variant="secondary"
            disabled={locked || running || !dirty}
            onClick={() => setContext(savedContext)}
          >
            Reset
          </Button>
          <Button
            variant="primary"
            icon={running ? undefined : "play"}
            disabled={locked || running || allPassed}
            onClick={runStep}
          >
            {primaryLabel}
          </Button>
        </div>
      </section>

      {/* Progress and Activity Log 80:238 */}
      <section className={styles.log}>
        <div className={styles.logHead}>
          <h2 className={styles.logTitle}>Progress + activity log</h2>
          <span className={styles.elapsed}>{clock(elapsed)} elapsed</span>
        </div>
        <ol className={styles.logList}>
          {log.map((e, i) => (
            <li
              key={e.id}
              className={styles.logRow}
              data-last={i === log.length - 1 || undefined}
            >
              <span className={styles.logTime}>{e.t}</span>
              <span
                className={styles.logDot}
                data-state={e.state}
                aria-hidden="true"
              />
              <span className={styles.logMessage}>{e.message}</span>
              <span className={styles.logState} data-state={e.state}>
                {e.state}
              </span>
            </li>
          ))}
        </ol>
      </section>

      {/* Correction and Lock Panel 80:263 */}
      <section className={styles.correction}>
        <h2 className={styles.correctionTitle}>{correction.title}</h2>
        <p className={styles.correctionDesc}>{correction.desc}</p>
        <textarea
          className={styles.note}
          aria-label={correction.title}
          placeholder={
            failed || regenerated
              ? "e.g. The button now says “Invite member” and opens a modal…"
              : "e.g. Wait for the modal before entering the member name…"
          }
          value={note}
          readOnly={locked}
          onChange={(e) => setNote(e.target.value)}
        />
        <div className={styles.correctionActions}>
          <Button
            size="sm"
            variant="secondary"
            disabled={locked || !note.trim()}
            onClick={() => setNote("")}
          >
            Save note
          </Button>
          <Button
            size="sm"
            variant="secondary"
            icon="refresh"
            disabled={locked || !failed}
            onClick={regenerate}
          >
            Re-generate
          </Button>
        </div>
        <div className={styles.lockRow}>
          <div className={styles.lockCopy}>
            <span className={styles.lockTitle}>{lockRow.title}</span>
            <span className={styles.lockHelper}>{lockRow.helper}</span>
          </div>
          <Button
            size="sm"
            variant="primary"
            disabled={!allPassed || locked}
            onClick={lock}
          >
            {lockRow.label}
          </Button>
        </div>
      </section>
    </div>
  );
}
