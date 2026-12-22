import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";

import { Button, Surface } from "@/components/ui";

import { ApiError, draftIdForRecording } from "./api";
import { DraftPage, Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";

type Problem = "missing" | "notfound" | "forbidden" | "unreachable" | "failed";

const COPY: Record<Problem, { title: string; body: string; retry: boolean }> = {
  missing: {
    title: "No recording selected",
    body: "Open a workflow from the TeachOnce recorder after you send it, or go back to your library.",
    retry: false,
  },
  notfound: {
    title: "We can't find that recording",
    body: "It may have been removed, or the link is incomplete. Record the workflow again to continue.",
    retry: false,
  },
  forbidden: {
    title: "This recording isn't approved for TeachOnce to use",
    body: "When you review a recording before sending it, allow TeachOnce to use it. Then send it again.",
    retry: false,
  },
  unreachable: {
    title: "TeachOnce isn't responding",
    body: "Your recording is safe. Check that TeachOnce is running and your connection works, then try again.",
    retry: true,
  },
  failed: {
    title: "We couldn't start your workflow",
    body: "Something went wrong on our side. Nothing was changed. Please try again.",
    retry: true,
  },
};

function classify(e: unknown): Problem {
  if (e instanceof ApiError) {
    if (e.kind === "network") return "unreachable";
    if (e.status === 404 || e.status === 422) return "notfound";
    if (e.status === 403) return "forbidden";
  }
  return "failed";
}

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
