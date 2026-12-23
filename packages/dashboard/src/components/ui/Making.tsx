import { Icon } from "@teachonce/shared";

import styles from "./Making.module.css";

/**
 * What the person is waiting for after sending a recording. Only two moments
 * are really known (the draft is being opened, then worked out), so there is
 * no percentage and nothing advances on a timer.
 */
export function Making({ phase, stalled = false }: { phase: "opening" | "working"; stalled?: boolean }) {
  return (
    <ul className={styles.making} role="list" aria-label="What is happening">
      <li data-state="done">
        <span className={styles.mark} aria-hidden="true">
          <Icon name="check" size={13} />
        </span>
        <span className={styles.title}>Recording sent</span>
      </li>
      <li data-state="now">
        <span className={styles.mark} aria-hidden="true">
          {stalled ? <Icon name="info" size={14} /> : <span className={styles.spinner} />}
        </span>
        <span className={styles.title}>
          {phase === "opening" ? "Opening your recording" : "Working out the steps"}
        </span>
        <span className={styles.detail}>
          {stalled
            ? "We lost contact with TeachOnce, so we can't see how far it is. We keep trying."
            : phase === "opening"
              ? "TeachOnce is picking up what you sent. You don't need to do anything."
              : "TeachOnce is turning what you did into a list of steps. You don't need to do anything."}
        </span>
      </li>
      <li data-state="next">
        <span className={styles.mark} aria-hidden="true">
          <Icon name="pencil" size={13} />
        </span>
        <span className={styles.title}>Then it's your turn</span>
        <span className={styles.detail}>You check the steps and answer any questions.</span>
      </li>
    </ul>
  );
}
