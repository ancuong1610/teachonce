import type { ButtonHTMLAttributes } from "react";

import { Icon, type IconName } from "@teachonce/shared";
import styles from "./IconButton.module.css";

/** Figma page 02 — Icon Button 14:65. Small 32 / Medium 36 / Large 44. */
type Size = "sm" | "md" | "lg";

export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  icon: IconName;
  /** Required: the button has no text, so it needs an accessible name. */
  label: string;
  size?: Size;
}

export function IconButton({
  icon,
  label,
  size = "md",
  className,
  type = "button",
  ...rest
}: IconButtonProps) {
  return (
    <button
      type={type}
      className={[styles.btn, styles[size], className ?? ""].filter(Boolean).join(" ")}
      aria-label={label}
      title={label}
      {...rest}
    >
      {/* Icon/Plus 14:2 is a 16px atom at every size. */}
      <Icon name={icon} size={16} />
    </button>
  );
}
