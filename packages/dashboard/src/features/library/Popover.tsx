import { useEffect, useRef, type ReactNode } from "react";

import styles from "./Popover.module.css";

/*
 * Figma page 05 — the shell shared by Schedule Popover 160:1537 and Workflow
 * Actions Menu 160:1555. Both are the same surface: radius 18, a 0.95-alpha
 * border, a 0.9 white ground over a blur, one shadow and one inset highlight.
 * Only the contents differ, so the shell is built once.
 *
 * Neither frame draws how it closes. A layer that traps the pointer without a
 * way out is a dead end, so it closes on Escape, on a click outside, and gives
 * focus somewhere inside itself when it opens.
 */

export interface PopoverProps {
  label: string;
  onClose: () => void;
  align?: "start" | "end";
  /** 160:1555 pads to 8 around its rows; 160:1537 pads to 18. */
  dense?: boolean;
  children: ReactNode;
}

export function Popover({ label, onClose, align = "start", dense = false, children }: PopoverProps) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    const onDown = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose();
    };
    window.addEventListener("keydown", onKey);
    /* Deferred: the same click that opened this would otherwise close it. */
    const id = window.setTimeout(() => window.addEventListener("pointerdown", onDown), 0);
    return () => {
      window.clearTimeout(id);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("pointerdown", onDown);
    };
  }, [onClose]);

  /* 195:5: popovers return focus correctly — to the control that opened them. */
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("button, [tabindex]")?.focus();
    return () => opener?.focus?.();
  }, []);

  return (
    <div
      ref={ref}
      className={styles.popover}
      data-align={align}
      data-dense={dense || undefined}
      role="dialog"
      aria-label={label}
    >
      {children}
    </div>
  );
}
