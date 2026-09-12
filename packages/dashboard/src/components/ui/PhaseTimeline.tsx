import { Icon } from "@teachonce/shared";

import { PhaseStep, type PhaseStepState } from "./PhaseStep";
import styles from "./PhaseTimeline.module.css";

/*
 * Figma page 03 — Phase Timeline 51:239.
 * Running 51:140 · Completed 51:173 · Stopped 51:206.
 *
 * Figma's description: "Use horizontal scrolling when workflows exceed four
 * visible phases." The lane scrolls rather than compressing the steps, because
 * the fixed step width is what keeps the labels readable.
 *
 * The three variants are the same lane with different step states and a
 * different summary line, so they arrive as data rather than as a `state` prop.
 * This replaces HorizontalStepper, which was built from an older reference —
 * the brief says to check that against this frame rather than ship two
 * steppers.
 */

export interface TimelinePhase {
  id: string;
  step: string;
  label: string;
  supportingText: string;
  state: PhaseStepState;
}

export interface PhaseTimelineProps {
  phases: TimelinePhase[];
  /** The line under the lane, e.g. "Running · Step 2 of 4 · Opening invite form". */
  summary: string;
  /** 51:173 sets this line green; the other two leave it neutral. */
  summaryTone?: "neutral" | "success";
  onNext?: () => void;
}

export function PhaseTimeline({
  phases,
  summary,
  summaryTone = "neutral",
  onNext,
}: PhaseTimelineProps) {
  return (
    <section className={styles.card}>
      <ol className={styles.lane}>
        {phases.map((phase, i) => (
          <li key={phase.id} className={styles.slot}>
            {/* Connector 51:148 — a connector is "travelled" when the phase
                before it is done, which is what makes the lane readable at a
                glance rather than a row of identical rules. */}
            {i > 0 && (
              <span
                className={styles.connector}
                data-travelled={phases[i - 1].state === "completed" || undefined}
                aria-hidden="true"
              />
            )}
            <PhaseStep
              step={phase.step}
              label={phase.label}
              supportingText={phase.supportingText}
              state={phase.state}
              compact
            />
          </li>
        ))}
      </ol>

      <div className={styles.footer}>
        <p className={styles.summary} data-tone={summaryTone}>
          {summary}
        </p>
        {onNext && (
          <button type="button" className={styles.next} onClick={onNext} aria-label="Next phase">
            <Icon name="chevron-right" size={16} />
          </button>
        )}
      </div>
    </section>
  );
}
