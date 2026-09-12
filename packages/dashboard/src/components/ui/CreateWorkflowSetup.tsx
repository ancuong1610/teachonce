import { Button } from "./Button";
import { TextAreaField, TextField } from "./Field";
import styles from "./CreateWorkflowSetup.module.css";

/*
 * Figma page 05 — Create Workflow Setup 170:501.
 * Empty 170:455 · Filled 170:478.
 *
 * Figma's own description carries the contract: "Collect only a recognizable
 * workflow name and outcome-oriented goal. Start stays disabled until both
 * fields are present. Continue opens Recorder Ready; recording itself begins
 * only from the toolbar Start control."
 *
 * So the two variants are not two components — Empty is Filled with both
 * fields blank. The card is controlled: it owns no text, only the rule that
 * gates its primary action.
 *
 * The fields are the page-02 primitives (Text Input 16:62, Textarea 17:57) and
 * the buttons are Button/Primary 9:36 and Button/Secondary 9:67, exactly as the
 * frame composes them.
 */

export interface CreateWorkflowSetupProps {
  name: string;
  goal: string;
  onNameChange: (value: string) => void;
  onGoalChange: (value: string) => void;
  onCancel: () => void;
  onStart: () => void;
  /** Blocks the action while the previous press is still being handled. */
  busy?: boolean;
}

export function CreateWorkflowSetup({
  name,
  goal,
  onNameChange,
  onGoalChange,
  onCancel,
  onStart,
  busy = false,
}: CreateWorkflowSetupProps) {
  const ready = name.trim().length > 0 && goal.trim().length > 0;

  return (
    <form
      className={styles.card}
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) onStart();
      }}
    >
      {/* Header 170:479 */}
      <div className={styles.header}>
        <h2 className={styles.title}>Create a new workflow</h2>
        <p className={styles.subtitle}>Tell TeachOnce what you're teaching before recording.</p>
      </div>

      {/* Form 170:482 */}
      <div className={styles.form}>
        <TextField
          label="Workflow name"
          hint="A short name you'll recognize later"
          placeholder="e.g. Add a new team member"
          value={name}
          onChange={(e) => onNameChange(e.target.value)}
        />
        <TextAreaField
          label="Goal"
          hint="Describe the intended outcome, not every click."
          placeholder="What should this workflow accomplish?"
          value={goal}
          onChange={(e) => onGoalChange(e.target.value)}
        />
      </div>

      {/* Browser recording note 170:493 — it says when recording starts, which
          is the one thing a user pressing "Start creating workflow" could
          reasonably get wrong. */}
      <p className={styles.note}>
        <span className={styles.noteDot} aria-hidden="true" />
        You'll choose the website next. Recording starts only after you press Start.
      </p>

      {/* Actions 170:496 */}
      <div className={styles.actions}>
        <Button type="button" variant="secondary" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" disabled={!ready || busy}>
          Start creating workflow
        </Button>
      </div>
    </form>
  );
}
