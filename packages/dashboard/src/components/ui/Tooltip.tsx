import type { ReactElement, ReactNode } from "react";
import { cloneElement, useId, useState } from "react";

import styles from "./Tooltip.module.css";

export type TooltipPlacement = "top" | "right" | "bottom" | "left";

export interface TooltipProps {
  content: ReactNode;
  placement?: TooltipPlacement;
  /** The control being described. Receives aria-describedby. */
  children: ReactElement<{ "aria-describedby"?: string }>;
}

/*
 * Figma page 02 — Tooltip 19:52. Placement Top | Right | Bottom | Left.
 *
 * 19:52: "never the sole carrier of essential content" — so this describes a
 * control, it does not replace its name. Wired with aria-describedby, never the
 * `title` attribute: `title` cannot be styled, is unreachable by keyboard and
 * is announced inconsistently.
 *
 * 195:5 requires the bubble to be inert to both the pointer and assistive tech
 * while hidden; it is removed from the tree entirely rather than merely faded.
 */
export function Tooltip({ content, placement = "top", children }: TooltipProps) {
  const id = useId();
  const [open, setOpen] = useState(false);

  return (
    <span
      className={styles.wrap}
      onPointerEnter={() => setOpen(true)}
      onPointerLeave={() => setOpen(false)}
      onFocusCapture={() => setOpen(true)}
      onBlurCapture={() => setOpen(false)}
    >
      {cloneElement(children, { "aria-describedby": open ? id : undefined })}
      {open && (
        <span id={id} role="tooltip" className={`${styles.tip} ${styles[placement]}`}>
          <span className={styles.bubble}>{content}</span>
          <span className={styles.arrow} aria-hidden="true" />
        </span>
      )}
    </span>
  );
}
