import type { InputHTMLAttributes } from "react";
import { useId } from "react";

import styles from "./Toggle.module.css";

/*
 * Figma page 02 — Toggle 18:98. Value(Off|On) x State(Default|Hover|Focus|Disabled).
 *
 * 18:98: "Binary preference control; always pair with a persistent visible
 * label." The label is therefore required, not optional — a bare switch has no
 * accessible name and 195:5 forbids state carried by colour alone.
 */
export interface ToggleProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "size"> {
  label: string;
  /** Hide the label visually; it still names the control for assistive tech. */
  labelHidden?: boolean;
}

export function Toggle({ label, labelHidden = false, className, ...rest }: ToggleProps) {
  const id = useId();
  return (
    <span className={`${styles.row} ${className ?? ""}`}>
      <input id={id} type="checkbox" role="switch" className={styles.input} {...rest} />
      <label htmlFor={id} className={styles.track} aria-hidden="true">
        <span className={styles.knob} />
      </label>
      <label htmlFor={id} className={labelHidden ? styles.srOnly : styles.label}>
        {label}
      </label>
    </span>
  );
}
