import { Icon } from "@teachonce/shared";

import styles from "./RecentRunRow.module.css";

/*
 * Figma page 03 — Recent Run Row 52:236.
 * Completed 52:200 · Running 52:209 · Failed 52:218 · Hover 52:227.
 *
 * Figma's description: "Message and icon preserve semantic meaning without
 * color reliance", and "Action adapts to evidence, live view, or failure logs."
 *
 * Every variant previews the same "Completed successfully" string, including
 * Failed — so all four text slots are props and none of the copy is inferred
 * from the state. The build brief calls this out explicitly.
 *
 * Hover is CSS, which leaves three real states.
 */

export type RunRowState = "completed" | "running" | "failed";

/** Reached by anyone who cannot see the tint or the glyph. */
const ANNOUNCE: Record<RunRowState, string> = {
  completed: "Completed",
  running: "Running",
  failed: "Failed",
};

export interface RecentRunRowProps {
  state: RunRowState;
  timestamp: string;
  message: string;
  duration: string;
  actionLabel: string;
  onAction?: () => void;
}

export function RecentRunRow({
  state,
  timestamp,
  message,
  duration,
  actionLabel,
  onAction,
}: RecentRunRowProps) {
  return (
    <div className={styles.row} data-state={state}>
      {/* Result icon 52:201 — a glyph, not a bare colour swatch. */}
      <span className={styles.result} aria-hidden="true">
        {state === "failed" ? "!" : state === "running" ? "•" : "✓"}
      </span>

      <span className={styles.srOnly}>{ANNOUNCE[state]}.</span>

      <span className={styles.timestamp}>{timestamp}</span>
      <span className={styles.message} title={message}>
        {message}
      </span>
      <span className={styles.duration}>{duration}</span>

      <button type="button" className={styles.action} onClick={onAction}>
        {actionLabel}
        <Icon name="external-link" size={13} />
      </button>
    </div>
  );
}
