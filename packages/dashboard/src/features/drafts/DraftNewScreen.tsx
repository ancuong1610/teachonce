import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { Button, Surface } from "@/components/ui";

import { draftIdForRecording } from "./api";
import { DraftPage, Spinner } from "./DraftPage";
import { classify, COPY, type Problem } from "./recordingProblem";
import styles from "./Drafts.module.css";

/**
 * /drafts/new?recording=<id> — turns a sent recording into one draft, then
 * moves on to it. The draft is created once per recording (see api.ts).
 */
export function DraftNewScreen() {
  const [params] = useSearchParams();
  const recording = params.get("recording")?.trim() ?? "";
  const navigate = useNavigate();
  const [attempt, setAttempt] = useState(0);
  const [problem, setProblem] = useState<Problem | null>(recording ? null : "missing");

  useEffect(() => {
    if (!recording) {
      setProblem("missing");
      return;
    }
    setProblem(null);
    let cancelled = false;
    draftIdForRecording(recording)
      .then((id) => {
        if (!cancelled) navigate(`/drafts/${encodeURIComponent(id)}`, { replace: true });
      })
      .catch((e: unknown) => {
        if (!cancelled) setProblem(classify(e));
      });
    return () => {
      cancelled = true;
    };
  }, [recording, attempt, navigate]);

  if (!problem) {
    return (
      <DraftPage title="Getting your workflow ready" announce="Getting your workflow ready" focusKey="start">
        <Surface padding="lg" className={styles.card}>
          <p className={styles.working}>
            <Spinner />
            TeachOnce is opening your recording.
          </p>
        </Surface>
      </DraftPage>
    );
  }

  const copy = COPY[problem];
  return (
    <DraftPage title={copy.title} focusKey={`start:${problem}`}>
      <Surface padding="lg" className={styles.card}>
        <p className={styles.body}>{copy.body}</p>
        <div className={styles.actions}>
          {copy.retry && (
            <Button variant="primary" size="lg" onClick={() => setAttempt((n) => n + 1)}>
              Try again
            </Button>
          )}
          <Button size="lg" variant={copy.retry ? "secondary" : "primary"} onClick={() => navigate("/library")}>
            Go to library
          </Button>
        </div>
      </Surface>
    </DraftPage>
  );
}
