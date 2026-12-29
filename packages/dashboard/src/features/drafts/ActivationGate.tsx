import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "@teachonce/shared";

import { Button, Surface } from "@/components/ui";

import { byHandMessage, effectLines, isAccountNamed, needsTurnOn, refusalMessage, refusalText } from "./activation";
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
  | { kind: "stuck"; text: string; connect: boolean; connectApp: string | null };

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
  const [connectApp, setConnectApp] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const latest = useRef(0);
  const sectionRef = useRef<HTMLElement>(null);
  const viewRef = useRef<View>({ kind: "loading" });
  const refusedRef = useRef<{ code: string; app: string | null; missing?: boolean } | null>(null);

  const load = useCallback(async (fromFocus = false) => {
    const call = ++latest.current;
    const prevView = viewRef.current;
    try {
      const data = await getActivation(draftId, revision);
      if (call !== latest.current) return;
      const nextView: View = { kind: "ready", data };
      viewRef.current = nextView;
      setView(nextView);

      const ref = refusedRef.current;
      if (ref?.code === "connection_needed") {
        const namedNow = isAccountNamed(data.summary, ref.app);
        /* Remembered, so a re-check in between cannot lose that it was missing. */
        if (!namedNow || prevView.kind === "stuck") ref.missing = true;
        const isByHand = data.summary.accounts.some(
          (a) => a.app === ref.app && a.account === null,
        );
        if (fromFocus && ref.missing && namedNow) {
          refusedRef.current = null;
          setMessage(null);
          setConnectApp(null);
        } else if (isByHand) {
          setMessage(byHandMessage(ref.app));
          setConnectApp(ref.app);
        }
      }
    } catch (e) {
      if (call !== latest.current) return;
      const code = e instanceof ApiError ? e.code : null;
      const app = e instanceof ApiError ? e.app : null;
      const status = e instanceof ApiError ? e.status : 0;
      if (status === 404 || code === "activation_not_applicable" || code === "run_not_configured") {
        viewRef.current = { kind: "skip" };
        setView({ kind: "skip" });
        return;
      }
      const text = refusalText(code, app);
      /* A failed re-check keeps what is on screen, such as a run being watched. */
      const nextView: View =
        !text && prevView.kind === "ready"
          ? prevView
          : {
              kind: "stuck",
              text: text ?? "Could not check this workflow right now.",
              connect: code === "connection_needed",
              connectApp: app,
            };
      viewRef.current = nextView;
      setView(nextView);
    }
  }, [draftId, revision]);

  useEffect(() => {
    viewRef.current = { kind: "loading" };
    refusedRef.current = null;
    setView({ kind: "loading" });
    setMessage(null);
    setConnectApp(null);
    void load(false);
  }, [load]);

  useEffect(() => {
    if (!refusal) return;
    refusedRef.current = { code: refusal.code, app: refusal.app };
    const summary = viewRef.current.kind === "ready" ? viewRef.current.data.summary : null;
    const isByHand =
      refusal.code === "connection_needed" &&
      Boolean(summary?.accounts.some((a) => a.app === refusal.app && a.account === null));
    setConnectApp(isByHand ? refusal.app : null);
    setMessage(refusalMessage(refusal.code, refusal.app, summary));
    sectionRef.current?.scrollIntoView?.({ block: "start" });
    void load(false);
    onRefusalSeen?.();
  }, [refusal?.at]);

  /* Coming back from another tab or from Apps: the details may have changed. */
  useEffect(() => {
    const again = () => void load(true);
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
    setConnectApp(null);
    refusedRef.current = null;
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
      await load(false);
    } catch (e) {
      const code = e instanceof ApiError ? e.code : null;
      const app = e instanceof ApiError ? e.app : null;
      if (code === "connection_needed") {
        refusedRef.current = { code, app };
      }
      const summary = viewRef.current.kind === "ready" ? viewRef.current.data.summary : null;
      const isByHand =
        code === "connection_needed" &&
        Boolean(summary?.accounts.some((a) => a.app === app && a.account === null));
      setConnectApp(isByHand ? app : null);
      setMessage(
        refusalMessage(code, app, summary) ??
          "Could not turn it on. Nothing was run. Please try again.",
      );
      if (needsTurnOn(code)) await load(false);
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
          {message && (
            <>
              {problem(message)}
              {connectApp && view.kind !== "stuck" && (
                <div className={styles.actions}>
                  <Button
                    type="button"
                    variant="primary"
                    size="md"
                    onClick={() =>
                      window.dispatchEvent(new CustomEvent("teachonce:open-apps", { detail: connectApp }))
                    }
                  >
                    Open Apps
                  </Button>
                </div>
              )}
            </>
          )}
          {view.kind === "loading" && (
            <p className={styles.working}>
              <Spinner />
              Just a moment.
            </p>
          )}
          {view.kind === "stuck" && (
            <>
              {view.text !== message && !connectApp && problem(view.text)}
              <div className={styles.actions}>
                {view.connect && (
                  <Button
                    type="button"
                    variant="primary"
                    size="md"
                    onClick={() =>
                      window.dispatchEvent(new CustomEvent("teachonce:open-apps", { detail: view.connectApp }))
                    }
                  >
                    Open Apps
                  </Button>
                )}
                <Button type="button" variant="secondary" size="md" onClick={() => void load(true)}>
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
