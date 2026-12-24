import { Icon } from "@teachonce/shared";

import styles from "./Drafts.module.css";

export const STEP_TABS = ["Steps", "Questions", "Try", "Ready"] as const;

interface StepTabsProps {
  /** How far the workflow has come; later tabs cannot be opened yet. */
  reached: number;
  shown: number;
  onShow: (index: number) => void;
}

export function StepTabs({ reached, shown, onShow }: StepTabsProps) {
  return (
    <nav aria-label="Parts of this workflow">
      <ol className={styles.tabs}>
        {STEP_TABS.map((label, i) => {
          const done = i < reached || reached === STEP_TABS.length - 1;
          return (
            <li key={label}>
              <button
                type="button"
                className={styles.tab}
                disabled={i > reached}
                aria-current={i === shown ? "step" : undefined}
                onClick={() => onShow(i)}
              >
                <span className={styles.tabMark} data-done={done || undefined} aria-hidden="true">
                  {done ? <Icon name="check" size={13} /> : i + 1}
                </span>
                {label}
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
