import type { ReactNode } from "react";

import styles from "./StatusPill.module.css";

/*
 * Figma page 02 — Status Badge 15:47.
 *
 * ⚠ Neutral (15:32), Warning (15:41) and Stopped (15:44) are identical in the
 * design: same surface-subtle fill, same text-secondary label, same indicator
 * asset. Only the default label string differs. Reported, not invented around —
 * Warning keeps an amber dot here only if the design later gives it one.
 */
export type BadgeTone = "neutral" | "success" | "recording" | "warning" | "stopped";

/** Workflow statuses the dashboard already uses, mapped onto the badge tones. */
const STATUS_TONE: Record<string, BadgeTone> = {
  /* A workflow that is *running* is not the screen recorder recording:
     ref 04 draws "Running" green. Badge tone Recording (red) is reserved
     for a live capture session. */
  running: "success",
  active: "success",
  success: "success",
  completed: "success",
  paused: "warning",
  stopped: "stopped",
  failed: "stopped",
  draft: "neutral",
  ready: "neutral",
};

function resolve(tone?: BadgeTone, status?: string): BadgeTone {
  if (tone) return tone;
  if (status && STATUS_TONE[status]) return STATUS_TONE[status];
  return "neutral";
}

export function StatusDot({ tone }: { tone: BadgeTone }) {
  return <span className={`${styles.dot} ${styles[tone]}`} aria-hidden="true" />;
}

export interface StatusPillProps {
  tone?: BadgeTone;
  /** Convenience: pass a workflow status and get the matching tone. */
  status?: string;
  /** Drop the pill background and render inline (dashboard rows use this). */
  subtle?: boolean;
  children: ReactNode;
}

export function StatusPill({ tone, status, subtle = false, children }: StatusPillProps) {
  const resolved = resolve(tone, status);
  return (
    <span
      className={`${styles.pill} ${styles[resolved]} ${subtle ? styles.subtle : ""}`}
    >
      <span className={`${styles.dot} ${styles[resolved]}`} aria-hidden="true" />
      {children}
    </span>
  );
}
