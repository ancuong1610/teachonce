import { Icon } from "@teachonce/shared";

import styles from "./Stages.module.css";

const STAGES = ["Check", "Try", "Approve"] as const;

/**
 * The three things a person does to a new workflow, always in this order.
 * A list without numbers in the markup, so it never reads as workflow steps.
 */
export function Stages({ done, current }: { done: number; current: number | null }) {
  return (
    <ul className={styles.stages} role="list" aria-label="Progress">
      {STAGES.map((name, i) => {
        const state = i < done ? "done" : i === current ? "current" : "next";
        return (
          <li
            key={name}
            className={styles.stage}
            data-state={state}
            aria-current={state === "current" ? "step" : undefined}
          >
            <span className={styles.mark} aria-hidden="true">
              {state === "done" ? <Icon name="check" size={13} /> : i + 1}
            </span>
            <span className={styles.name}>{name}</span>
            {state === "done" && <span className={styles.srOnly}>done</span>}
          </li>
        );
      })}
    </ul>
  );
}
