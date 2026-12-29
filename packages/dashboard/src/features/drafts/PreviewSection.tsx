/*
 * The first step of Try: one real email, the row it would add, and "Is this right?".
 * Reading it writes nothing. Yes starts the real test, no goes to "Change something".
 */
import { useRef, useState } from "react";

import { Button, Surface } from "@/components/ui";

import { ApiError, getPreview, type Preview } from "./api";
import { Spinner } from "./DraftPage";
import drafts from "./Drafts.module.css";
import styles from "./Preview.module.css";
import { EmailBlock, RowBlock } from "./PreviewBlocks";
import { toBlocks } from "./previewModel";

const PROBLEMS: Record<string, string> = {
  preview_unavailable: "A preview is not available here.",
  trial_not_configured: "Test runs are not set up yet.",
  reconnect: "Gmail needs to be connected again.",
};
const PROBLEM = "TeachOnce could not show a preview.";

type State =
  | { at: "start" }
  | { at: "reading" }
  | { at: "shown"; preview: Preview; wrong: boolean }
  | { at: "problem"; text: string };

export interface PreviewSectionProps {
  draftId: string;
  revision: number;
  busy: boolean;
  /** Start the real test on the test sheet. */
  onTry: () => void;
  onReject: () => void;
  /** The person says this column, or the choice of email (null), is wrong. */
  onWrong: (column: string | null) => void;
}

export function PreviewSection({ draftId, revision, busy, onTry, onReject, onWrong }: PreviewSectionProps) {
  const [state, setState] = useState<State>({ at: "start" });
  const reading = useRef(false);

  const read = async () => {
    if (reading.current) return;
    reading.current = true;
    setState({ at: "reading" });
    try {
      const preview = await getPreview(draftId, revision);
      setState({ at: "shown", preview, wrong: false });
    } catch (error) {
      const code = error instanceof ApiError ? error.code : null;
      /* Makes the sign-in card above check the accounts again. */
      if (code === "reconnect") window.dispatchEvent(new Event("teachonce:apps-changed"));
      setState({ at: "problem", text: (code && PROBLEMS[code]) || PROBLEM });
    } finally {
      reading.current = false;
    }
  };

  const tryButton = (label: string, variant: "primary" | "secondary") => (
    <Button variant={variant} size="lg" icon="flask" disabled={busy} onClick={onTry}>
      {label}
    </Button>
  );

  const rejectButton = (
    <Button size="lg" variant="ghost" disabled={busy} onClick={onReject}>
      Reject
    </Button>
  );

  const shown = state.at === "shown" ? state : null;
  const blocks = shown && shown.preview.email ? toBlocks(shown.preview) : null;

  return (
    <Surface padding="lg" className={drafts.card}>
      <h2 id="try-h" className={drafts.h2}>
        {blocks ? "Before and after" : "See it before it writes"}
      </h2>

      {state.at === "start" && (
        <>
          <p className={drafts.body}>
            TeachOnce reads one of your real emails and shows the row it would add. Nothing is written.
          </p>
          <div className={drafts.actions}>
            <Button variant="primary" size="lg" icon="flask" disabled={busy} onClick={() => void read()}>
              Show me a preview
            </Button>
            <Button size="lg" disabled={busy} onClick={onReject}>
              Reject
            </Button>
          </div>
        </>
      )}

      {state.at === "reading" && (
        <p role="status" className={drafts.working}>
          <Spinner />
          Reading your newest matching email. Nothing is being written.
        </p>
      )}

      {state.at === "problem" && (
        <>
          <p role="alert" className={drafts.body}>
            {state.text} Nothing was written.
          </p>
          <div className={drafts.actions}>
            <Button variant="primary" size="lg" disabled={busy} onClick={() => void read()}>
              Try the preview again
            </Button>
            {tryButton("Test without a preview", "secondary")}
            {rejectButton}
          </div>
        </>
      )}

      {shown && !blocks && (
        <>
          <p role="status" className={drafts.body}>
            No email matches right now, so there is nothing to show. Nothing was written.
          </p>
          <div className={drafts.actions}>
            <Button variant="primary" size="lg" disabled={busy} onClick={() => void read()}>
              Look again
            </Button>
            <Button size="lg" disabled={busy} onClick={() => onWrong(null)}>
              Change the search
            </Button>
            {tryButton("Test anyway", "secondary")}
            {rejectButton}
          </div>
        </>
      )}

      {shown && blocks && (
        <div role="status" className={styles.preview}>
          <div>
            <h3 className={styles.label}>Your email</h3>
            <EmailBlock fields={blocks.fields} />
          </div>
          <div>
            <h3 className={styles.label}>The row it would add to your test sheet</h3>
            <RowBlock cells={blocks.cells} onPick={shown.wrong ? onWrong : undefined} />
          </div>
          <p className={drafts.body}>Nothing has been written yet.</p>
          {shown.wrong ? (
            <>
              <p className={styles.question}>Press the cell that is wrong.</p>
              <div className={drafts.actions}>
                <Button size="lg" disabled={busy} onClick={() => onWrong(null)}>
                  It is the wrong email
                </Button>
                <Button size="lg" variant="ghost" onClick={() => setState({ ...shown, wrong: false })}>
                  Back
                </Button>
              </div>
            </>
          ) : (
            <>
              <p className={styles.question}>Is this right?</p>
              <p className={drafts.body}>
                Yes runs one test: it reads up to 5 emails and adds their rows to your test Google Sheet,
                leaving out rows already there.
              </p>
              <div className={drafts.actions}>
                {tryButton("Yes, test it", "primary")}
                <Button size="lg" disabled={busy} onClick={() => setState({ ...shown, wrong: true })}>
                  No, something is wrong
                </Button>
                {rejectButton}
              </div>
            </>
          )}
        </div>
      )}
    </Surface>
  );
}
