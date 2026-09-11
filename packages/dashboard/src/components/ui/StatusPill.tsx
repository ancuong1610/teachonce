import type { ReactNode } from "react";

import styles from "./StatusPill.module.css";

type Tone = "running" | "success" | "neutral" | "stopped" | "warning";

const DOT_TONE: Record<string, Tone> = {
  running: "running",
  active: "success",
  success: "success",
  paused: "warning",
  stopped: "stopped",
  failed: "stopped",
  draft: "neutral",
};

export function StatusDot({ tone }: { tone: Tone }) {
  return <span className={`${styles.dot} ${styles[tone]}`} aria-hidden="true" />;
}

export interface StatusPillProps {
  tone?: Tone;
  /** Convenience: pass a workflow status string and get the right tone. */
  status?: keyof typeof DOT_TONE;
  children: ReactNode;
  subtle?: boolean;
}

export function StatusPill({ tone, status, subtle = false, children }: StatusPillProps) {
  const resolved: Tone = tone ?? (status ? DOT_TONE[status] : "neutral");
  return (
    <span className={`${styles.pill} ${styles[resolved]} ${subtle ? styles.subtle : ""}`}>
      <span className={`${styles.dot} ${styles[resolved]}`} aria-hidden="true" />
      {children}
    </span>
  );
}
