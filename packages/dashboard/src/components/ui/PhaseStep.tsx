import styles from "./PhaseStep.module.css";

/*
 * Figma page 03 — Phase Step 50:164.
 * Completed 50:140 · Active 50:146 · Upcoming 50:152 · Failed 50:158.
 *
 * Figma's description: "State is always conveyed through ring, marker, and
 * label treatment." Three carriers, so the dot under the label is not
 * decoration and always ships.
 *
 * Active is drawn at 48px against 42px for the rest. The row reserves the
 * larger height either way, so the bigger ring does not shift its neighbours.
 */

export type PhaseStepState = "completed" | "active" | "upcoming" | "failed";

const ANNOUNCE: Record<PhaseStepState, string> = {
  completed: "Completed",
  active: "Running now",
  upcoming: "Not started",
  failed: "Failed",
};

export interface PhaseStepProps {
  step: string;
  label: string;
  supportingText: string;
  state: PhaseStepState;
  /** 132 inside Phase Timeline 51:140, 164 as a standalone. */
  compact?: boolean;
}

export function PhaseStep({ step, label, supportingText, state, compact = false }: PhaseStepProps) {
  return (
    <div className={styles.step} data-state={state} data-compact={compact || undefined}>
      <span className={styles.indicator} aria-hidden="true">
        {step}
      </span>
      <span className={styles.label} title={label}>
        {label}
      </span>
      <span className={styles.supporting} title={supportingText}>
        {supportingText}
      </span>
      <span className={styles.marker} aria-hidden="true" />
      <span className={styles.srOnly}>
        Phase {step}, {label}. {ANNOUNCE[state]}.
      </span>
    </div>
  );
}
