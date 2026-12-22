import type { ReactNode } from "react";

import styles from "./StatusPill.module.css";

export type BadgeTone = "neutral" | "success" | "recording" | "warning" | "stopped";

const STATUS_TONE: Record<string, BadgeTone> = {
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
