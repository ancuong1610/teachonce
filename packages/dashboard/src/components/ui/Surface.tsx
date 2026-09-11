import type { HTMLAttributes } from "react";

import styles from "./Surface.module.css";

export interface SurfaceProps extends HTMLAttributes<HTMLDivElement> {
  /** `panel` = solid card, `glass` = translucent blurred, `sunken` = inset well. */
  variant?: "panel" | "glass" | "sunken";
  padding?: "none" | "sm" | "md" | "lg";
}

export function Surface({
  variant = "panel",
  padding = "md",
  className,
  ...rest
}: SurfaceProps) {
  const classes = [styles.surface, styles[variant], styles[`p-${padding}`], className ?? ""]
    .filter(Boolean)
    .join(" ");
  return <div className={classes} {...rest} />;
}
