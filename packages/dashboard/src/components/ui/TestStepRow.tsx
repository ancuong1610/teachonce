import styles from "./TestStepRow.module.css";

/*
 * Figma page 04 — Test Step Row 75:225.
 *
 * Pending 75:200 · Active 75:206 · Passed 75:213 · Failed 75:219.
 *
 * The component description in Figma states the rule this set follows: "State
 * meaning is conveyed with border, indicator, and label — not color alone."
 * Every state here changes the border weight or the indicator fill as well as
 * the tint, and Active adds the LIVE label.
 *
 * ⚠ This set is drawn from a different palette than the page-03 recorder
 * components: a violet accent that exists nowhere else in TeachOnce, plus its
 * own greys. Values are kept exactly as drawn so the row matches its frame;
 * the reconciliation is logged in docs/handover.md rather than guessed at here.
 */

export type TestStepState = "pending" | "active" | "passed" | "failed";

export interface TestStepRowProps {
  /** Displayed in the indicator. A string, so "2a" is representable. */
  step: string;
  title: string;
  /** What the step does, e.g. "Click action". */
  actionType: string;
  state?: TestStepState;
  onClick?: () => void;
}

/** Read out to anyone who cannot see the tint or the border. */
const ANNOUNCE: Record<TestStepState, string> = {
  pending: "Not run yet",
  active: "Running now",
  passed: "Passed",
  failed: "Failed",
};

export function TestStepRow({
  step,
  title,
  actionType,
  state = "pending",
  onClick,
}: TestStepRowProps) {
  return (
    <button
      type="button"
      className={styles.row}
      data-state={state}
      onClick={onClick}
      aria-current={state === "active" ? "step" : undefined}
    >
      {/* Step indicator 75:201 — 32px pill. Active inverts it, which is the
          non-colour half of the signal. */}
      <span className={styles.indicator} aria-hidden="true">
        {step}
      </span>

      <span className={styles.copy}>
        <span className={styles.title}>{title}</span>
        <span className={styles.action}>{actionType}</span>
      </span>

      {/* 75:212 — only Active carries it. */}
      {state === "active" && <span className={styles.live}>LIVE</span>}

      <span className={styles.sr}>
        Step {step}. {ANNOUNCE[state]}.
      </span>
    </button>
  );
}
