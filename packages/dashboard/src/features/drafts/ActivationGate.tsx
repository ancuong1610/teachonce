import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "@teachonce/shared";

import { Button, Surface } from "@/components/ui";

import { effectLines, needsTurnOn, refusalText } from "./activation";
import { ApiError } from "./api";
import { APP_LABEL } from "./connections";
import { Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import { activate, getActivation, type ActivationSummary } from "./runsApi";

export interface Refusal {
  code: string;
  app: string | null;
  /** Changes on every refusal, so the same one twice still refreshes. */
  at: number;
}

export interface ActivationGateProps {
  draftId: string;
  revision: number;
  refusal: Refusal | null;
  /** The card has taken the refusal over; it must not show again later. */
  onRefusalSeen?: () => void;
  /** Set when Run or "Set time" was pressed in the library. */
  ask?: number;
  onAsked?: () => void;
  /** `on` is false while the owner has not said yes to these exact details. */
  children: (on: boolean) => ReactNode;
}

type View =
  | { kind: "loading" }
  /* No turn-on step on this server or for this workflow: behave as before. */
  | { kind: "skip" }
  | { kind: "ready"; data: ActivationSummary }
  | { kind: "stuck"; text: string; connect: boolean };

export function ActivationGate({
  draftId,
  revision,
  refusal,
  onRefusalSeen,
  ask,
  onAsked,
  children,
}: ActivationGateProps) {
  const [view, setView] = useState<View>({ kind: "loading" });
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const latest = useRef(0);
  const sectionRef = useRef<HTMLElement>(null);

  const load = useCallback(async () => {
    const call = ++latest.current;
    try {
      const data = await getActivation(draftId, revision);
      if (call !== latest.current) return;
      setView({ kind: "ready", data });
      /* A successful check means nothing is disconnected any more. */
      setMessage((old) => (old?.includes("is not connected") ? null : old));
    } catch (e) {
      if (call !== latest.current) return;
      const code = e instanceof ApiError ? e.code : null;
      const status = e instanceof ApiError ? e.status : 0;
      if (status === 404 || code === "activation_not_applicable" || code === "run_not_configured") {
        setView({ kind: "skip" });
        return;
      }
      const text = refusalText(code, e instanceof ApiError ? e.app : null);
      /* A failed re-check keeps what is on screen, such as a run being watched. */
      setView((old) =>
        !text && old.kind === "ready"
          ? old
          : {
              kind: "stuck",
              text: text ?? "Could not check this workflow right now.",
              connect: code === "connection_needed",
            },
      );
    }
  }, [draftId, revision]);

  useEffect(() => {
    setView({ kind: "loading" });
    setMessage(null);
    void load();
  }, [load]);

  useEffect(() => {
    if (!refusal) return;
    setMessage(refusalText(refusal.code, refusal.app));
    void load();
    onRefusalSeen?.();
  }, [refusal?.at]);

  /* Coming back from another tab or from Apps: the details may have changed. */
  useEffect(() => {
    const again = () => void load();
    window.addEventListener("focus", again);
    window.addEventListener("teachonce:apps-changed", again);
    return () => {
      window.removeEventListener("focus", again);
      window.removeEventListener("teachonce:apps-changed", again);
    };
  }, [load]);

  /* Asked to run before the yes: the button they want is here, so bring it up. */
  useEffect(() => {
    if (!ask || view.kind !== "ready" || view.data.activated) return;
    onAsked?.();
    setMessage(refusalText("activation_required"));
    sectionRef.current?.scrollIntoView?.({ block: "start" });
  }, [ask, view]);

  async function turnOn(seen: ActivationSummary) {
    setBusy(true);
    setMessage(null);
    try {
      try {
        await activate(draftId, revision, seen.snapshotToken);
      } catch (e) {
        if (!(e instanceof ApiError) || e.code !== "activation_expired") throw e;
        /* Every check replaces the token. Same details: the yes still holds. */
        const fresh = await getActivation(draftId, revision);
        if (JSON.stringify(fresh.summary) !== JSON.stringify(seen.summary)) throw e;
        await activate(draftId, revision, fresh.snapshotToken);
      }
      await load();
    } catch (e) {
      const code = e instanceof ApiError ? e.code : null;
      setMessage(
        refusalText(code, e instanceof ApiError ? e.app : null) ??
          "Could not turn it on. Nothing was run. Please try again.",
      );
      if (needsTurnOn(code)) await load();
    } finally {
      setBusy(false);
    }
  }

  if (view.kind === "skip") return <>{children(true)}</>;

  const problem = (text: string) => (
    <p role="alert" className={styles.problem}>
      <Icon name="info" size={16} />
      <span>{text}</span>
    </p>
  );

  const details = ({ summary }: ActivationSummary) => (
    <>
      <p className={styles.stepLabel}>What will run</p>
      <ul className={styles.plainList}>
        {effectLines(summary).map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      <p className={styles.stepLabel}>Accounts</p>
      <ul className={styles.plainList}>
        {summary.accounts.map(({ app, account }) => (
          <li key={app}>
            {APP_LABEL[app]}: {account ?? "the account set up by hand"}
          </li>
        ))}
      </ul>
      <p className={styles.stepLabel}>Sheet it writes to</p>
      <p className={styles.body}>
        Tab “{summary.target.sheetName}”.{" "}
        <a href={summary.target.url} target="_blank" rel="noreferrer">
          Open the sheet
        </a>
      </p>
    </>
  );

  return (
    <>
      <section ref={sectionRef} aria-labelledby="turn-on-h" className={styles.section}>
        <h2 id="turn-on-h" className={styles.h2}>
          {view.kind === "ready" && view.data.activated ? "Turned on" : "Turn it on"}
        </h2>
        <Surface padding="lg" className={styles.card}>
          {message && problem(message)}
          {view.kind === "loading" && (
            <p className={styles.working}>
              <Spinner />
              Just a moment.
            </p>
          )}
          {view.kind === "stuck" && (
            <>
              {view.text !== message && problem(view.text)}
              <div className={styles.actions}>
                {view.connect && (
                  <Button
                    type="button"
                    variant="primary"
                    size="md"
                    onClick={() => window.dispatchEvent(new Event("teachonce:open-apps"))}
                  >
                    Open Apps
                  </Button>
                )}
                <Button type="button" variant="secondary" size="md" onClick={() => void load()}>
                  Check again
                </Button>
              </div>
            </>
          )}
          {view.kind === "ready" && !view.data.liveEnabled && (
            <p className={styles.note}>
              <Icon name="info" size={16} />
              <span>Real runs are switched off on this computer for now, so nothing will run yet.</span>
            </p>
          )}
          {view.kind === "ready" &&
            (view.data.activated ? (
              <details>
                <summary className={styles.body}>You checked and turned this on. Show details</summary>
                {details(view.data)}
              </details>
            ) : (
              <>
                {details(view.data)}
                <p className={styles.reason}>
                  Turning it on runs nothing by itself. It runs when you press Run now, or daily if
                  you switch that on.
                </p>
                <div className={styles.actions}>
                  <Button
                    type="button"
                    variant="primary"
                    size="lg"
                    icon="check"
                    disabled={busy}
                    onClick={() => void turnOn(view.data)}
                  >
                    {busy ? "Turning on…" : "Turn on"}
                  </Button>
                </div>
              </>
            ))}
        </Surface>
      </section>
      {children(view.kind === "ready" && view.data.activated)}
    </>
  );
}
