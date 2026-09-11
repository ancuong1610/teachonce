import type { ReactNode } from "react";

import styles from "./WindowFrame.module.css";

export interface WindowFrameProps {
  children: ReactNode;
  className?: string;
}

/** macOS-style rounded application window used by the desktop screens. */
export function WindowFrame({ children, className }: WindowFrameProps) {
  return (
    <div className={`${styles.window} ${className ?? ""}`}>
      <div className={styles.lights} aria-hidden="true">
        <span data-c="red" />
        <span data-c="amber" />
        <span data-c="green" />
      </div>
      {children}
    </div>
  );
}
