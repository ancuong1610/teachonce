import type { ButtonHTMLAttributes, ReactNode } from "react";

import { Icon, type IconName } from "../components/Icon";
import styles from "./Button.module.css";

/** Figma page 02 — Button/Primary 9:36, Secondary 9:67, Ghost 9:98. */
type Variant = "primary" | "secondary" | "ghost";
/** Small 32px, Medium 36px (--size-control), Large 44px (--size-hit-target). */
type Size = "sm" | "md" | "lg";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  icon?: IconName;
  iconRight?: IconName;
  block?: boolean;
  children?: ReactNode;
}

const ICON_SIZE: Record<Size, number> = { sm: 15, md: 16, lg: 16 };

export function Button({
  variant = "secondary",
  size = "md",
  icon,
  iconRight,
  block = false,
  className,
  children,
  type = "button",
  ...rest
}: ButtonProps) {
  const classes = [
    styles.btn,
    styles[variant],
    styles[size],
    block ? styles.block : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <button type={type} className={classes} {...rest}>
      {icon && <Icon name={icon} size={ICON_SIZE[size]} />}
      {children && <span>{children}</span>}
      {iconRight && <Icon name={iconRight} size={ICON_SIZE[size]} />}
    </button>
  );
}
