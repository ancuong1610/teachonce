import styles from "./RunStatus.module.css";

/*
 * Figma page 03 — Run Status 44:145.
 * Running 44:130 · Completed 44:133 · Stopped 44:136 · Failed 44:139 · Draft 44:142.
 *
 * Figma's description: "Semantic workflow execution states with a dot plus
 * label so meaning does not rely on color alone." Both halves always ship, so
 * the label is not optional.
 *
 * ⚠ This is the second status pill in the kit. Status Badge 15:47 (page 02,
 * built as StatusPill) covers neutral/success/recording/warning/stopped and
 * overlaps this set almost completely. The build brief requires Workflow Row to
 * consume Run Status specifically, so both exist for now. Logged in
 * docs/handover.md.
 */

export type RunState = "running" | "completed" | "stopped" | "failed" | "draft";

const DEFAULT_LABEL: Record<RunState, string> = {
  running: "Running",
  completed: "Completed",
  stopped: "Stopped",
  failed: "Failed",
  draft: "Draft",
};

export interface RunStatusProps {
  state: RunState;
  /** Overrides the state's own word. */
  label?: string;
}

export function RunStatus({ state, label }: RunStatusProps) {
  return (
    <span className={styles.pill} data-state={state}>
      <span className={styles.dot} aria-hidden="true" />
      {label ?? DEFAULT_LABEL[state]}
    </span>
  );
}
