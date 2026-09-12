import styles from "./EmptyDetailState.module.css";

/*
 * Figma page 05 — Empty Detail State 163:1909 (Empty Library) and 163:1915
 * (Search Empty). One card, 520x250, with different copy and a different
 * action; the two frames differ in nothing else.
 */

export interface EmptyDetailStateProps {
  title: string;
  description: string;
  actionLabel: string;
  onAction: () => void;
}

export function EmptyDetailState({
  title,
  description,
  actionLabel,
  onAction,
}: EmptyDetailStateProps) {
  return (
    <div className={styles.card}>
      <span className={styles.mark} aria-hidden="true" />
      <p className={styles.title}>{title}</p>
      <p className={styles.description}>{description}</p>
      <button type="button" className={styles.action} onClick={onAction}>
        {actionLabel}
      </button>
    </div>
  );
}
