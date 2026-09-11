import type { ButtonHTMLAttributes } from "react";

import { Icon, type IconName } from "@teachonce/shared";
import styles from "./IconButton.module.css";

export interface IconButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  icon: IconName;
  label: string;
  size?: "sm" | "md";
  tone?: "default" | "plain";
}

export function IconButton({
  icon,
  label,
  size = "md",
  tone = "default",
  className,
  type = "button",
  ...rest
}: IconButtonProps) {
  const classes = [styles.btn, styles[size], styles[tone], className ?? ""]
    .filter(Boolean)
    .join(" ");
  return (
    <button type={type} className={classes} aria-label={label} title={label} {...rest}>
      <Icon name={icon} size={size === "sm" ? 16 : 18} />
    </button>
  );
}
