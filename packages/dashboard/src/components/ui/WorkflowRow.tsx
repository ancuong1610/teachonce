import { Icon, type IconName } from "@teachonce/shared";

import { IconButton } from "./IconButton";
import { RunStatus, type RunState } from "./RunStatus";
import styles from "./WorkflowRow.module.css";

/*
 * Figma page 03 — Workflow Row 45:235.
 * Default 45:130 · Hover 45:151 · Selected 45:172 · Stopped 45:193 · Disabled 45:214.
 *
 * Figma's description: "Preserve fixed column widths across all rows." The
 * identity column is 220, each metric column 76, the rate column 42. They are
 * fixed here for the same reason — a row whose columns size to their content
 * makes a list impossible to scan.
 *
 * Hover is CSS. Stopped is not a visual state at all: the row is drawn exactly
 * like Default and only the Run Status inside it changes, so it arrives through
 * `state` rather than as a row variant. Disabled shows Draft, never a live
 * status.
 *
 * The 44px tile holds "＋" in every frame, which is placeholder art; the real
 * workflows carry an icon name, so the tile renders that.
 */

export interface WorkflowRowProps {
  title: string;
  description: string;
  icon: IconName;
  state: RunState;
  triggerLabel: string;
  lastRunLabel: string;
  successRate: number;
  selected?: boolean;
  /** A draft that cannot be run yet; shows Draft and stops taking input. */
  disabled?: boolean;
  onClick?: () => void;
  onActions?: () => void;
}

export function WorkflowRow({
  title,
  description,
  icon,
  state,
  triggerLabel,
  lastRunLabel,
  successRate,
  selected = false,
  disabled = false,
  onClick,
  onActions,
}: WorkflowRowProps) {
  return (
    <div
      className={styles.row}
      data-selected={selected || undefined}
      data-disabled={disabled || undefined}
    >
      {/* The whole row is the target, but the actions button sits inside it, so
          the row's own hit area is a button behind the content rather than a
          wrapper around it. */}
      <button
        type="button"
        className={styles.hit}
        onClick={onClick}
        disabled={disabled}
        aria-current={selected || undefined}
      >
        <span className={styles.srOnly}>{title}</span>
      </button>

      <span className={styles.icon} aria-hidden="true">
        <Icon name={icon} size={22} />
      </span>

      <span className={styles.identity}>
        <span className={styles.title}>{title}</span>
        <span className={styles.description}>{description}</span>
      </span>

      <span className={styles.metrics}>
        <RunStatus state={disabled ? "draft" : state} />

        <span className={styles.column}>
          <span className={styles.columnLabel}>TRIGGER</span>
          <span className={styles.columnValue} title={triggerLabel}>
            {triggerLabel}
          </span>
        </span>

        <span className={styles.column}>
          <span className={styles.columnLabel}>LAST RUN</span>
          <span className={styles.columnValue} title={lastRunLabel}>
            {lastRunLabel}
          </span>
        </span>

        <span className={`${styles.column} ${styles.rate}`}>
          <span className={styles.columnLabel}>RATE</span>
          <span className={`${styles.columnValue} ${styles.rateValue}`}>{successRate}%</span>
        </span>

        <IconButton
          icon="ellipsis"
          size="sm"
          label={`Actions for ${title}`}
          onClick={onActions}
          disabled={disabled}
          className={styles.actions}
        />
      </span>
    </div>
  );
}
