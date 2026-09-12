import { Popover } from "./Popover";
import styles from "./SchedulePopover.module.css";

/*
 * Figma page 05 — Schedule Popover 160:1537, 360 wide.
 *
 * The frame shows three settings as rows with a right-aligned value, the first
 * one on a filled ground. That fill is selection, not decoration: it marks the
 * row being edited, so it follows the row the user is on rather than always
 * sitting on Frequency.
 */

export interface ScheduleOption {
  id: string;
  label: string;
  value: string;
}

export interface SchedulePopoverProps {
  options: ScheduleOption[];
  activeId: string;
  onActivate: (id: string) => void;
  onCancel: () => void;
  onSave: () => void;
}

export function SchedulePopover({
  options,
  activeId,
  onActivate,
  onCancel,
  onSave,
}: SchedulePopoverProps) {
  return (
    <Popover label="Schedule workflow" onClose={onCancel}>
      <div className={styles.header}>
        <p className={styles.title}>Schedule workflow</p>
        <p className={styles.description}>Choose when this workflow runs.</p>
      </div>

      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          className={styles.option}
          data-active={o.id === activeId || undefined}
          onClick={() => onActivate(o.id)}
        >
          <span className={styles.optionLabel}>{o.label}</span>
          <span className={styles.optionValue}>{o.value}</span>
        </button>
      ))}

      <div className={styles.actions}>
        <button type="button" className={styles.cancel} onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className={styles.save} onClick={onSave}>
          Save schedule
        </button>
      </div>
    </Popover>
  );
}
