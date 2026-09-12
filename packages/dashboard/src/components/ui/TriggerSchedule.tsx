import { Icon } from "@teachonce/shared";

import styles from "./TriggerSchedule.module.css";

/*
 * Figma page 03 — Trigger Schedule 43:170.
 * Default 43:130 · Hover 43:138 · Focus 43:146 · Unset 43:154 · Disabled 43:162.
 *
 * Figma's description: "Use Unset to invite setup; Default for configured
 * schedules." Unset is drawn with the same chrome as Default — the variants all
 * carry the same "Daily · 09:00" preview string — so the difference has to come
 * from the data. No value means unset, and the control says so.
 *
 * Hover and Focus are CSS, which leaves `value` and `disabled` as the props.
 */

export interface TriggerScheduleProps {
  /** Absent means no schedule is set yet. */
  value?: string;
  eyebrow?: string;
  disabled?: boolean;
  onClick?: () => void;
}

export function TriggerSchedule({
  value,
  eyebrow = "TRIGGER",
  disabled = false,
  onClick,
}: TriggerScheduleProps) {
  return (
    <button
      type="button"
      className={styles.control}
      data-unset={value ? undefined : true}
      disabled={disabled}
      onClick={onClick}
    >
      <span className={styles.icon} aria-hidden="true">
        <Icon name="clock" size={28} />
      </span>
      <span className={styles.labels}>
        <span className={styles.eyebrow}>{eyebrow}</span>
        <span className={styles.value}>{value ?? "Set a schedule"}</span>
      </span>
    </button>
  );
}
