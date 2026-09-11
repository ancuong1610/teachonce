import { Icon } from "@teachonce/shared";
import type { WorkflowStepView } from "@teachonce/shared";
import styles from "./HorizontalStepper.module.css";

export function HorizontalStepper({ steps }: { steps: WorkflowStepView[] }) {
  return (
    <div className={styles.wrap}>
      <ol className={styles.track}>
        {steps.map((step, i) => (
          <li key={step.id} className={styles.item} data-state={step.state}>
            {i > 0 && <span className={styles.connector} aria-hidden="true" />}
            {/* Ref 04: the circle always shows the number; state lives in the
                marker underneath, not in a filled circle. */}
            <span className={styles.node}>{step.index}</span>
            <span className={styles.title}>{step.title}</span>
            <span className={styles.caption}>{step.caption}</span>
            <span className={styles.mark} aria-hidden="true">
              {step.state === "done" && <Icon name="check-circle" size={16} />}
              {step.state === "current" && <span className={styles.markDot} />}
              {step.state === "upcoming" && <span className={styles.markRing} />}
            </span>
          </li>
        ))}
      </ol>
      <button className={styles.pager} type="button" aria-label="Show later steps">
        <Icon name="chevron-right" size={16} />
      </button>
    </div>
  );
}
