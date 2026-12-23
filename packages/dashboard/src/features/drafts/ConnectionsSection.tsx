import { useCallback, useEffect, useRef, useState } from "react";

import { useSearchParams } from "react-router-dom";

import { Icon } from "@teachonce/shared";

import { Button, StatusPill, Surface, type BadgeTone } from "@/components/ui";

import { ApiError } from "./api";
import { actionsFor, APP_LABEL, isSafeAuthorizeUrl, returnMessage } from "./connections";
import { Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import {
  canStartConnection,
  getConnections,
  removeConnection,
  startConnection,
  type ConnectionApp,
  type ConnectionEntry,
  type ConnectionStatus,
} from "./runsApi";

const STATUS_META: Record<ConnectionStatus, { tone: BadgeTone; text: string }> = {
  connected: { tone: "success", text: "Connected" },
  not_checked: { tone: "neutral", text: "Not checked yet" },
  not_connected: { tone: "stopped", text: "Not connected" },
  reconnect: { tone: "warning", text: "Sign in again" },
};

const NOT_CONNECTED_NOTE = "Ask the person who set up TeachOnce to connect this account.";

type ViewState = "loading" | "ready" | "error" | "hidden";

export function ConnectionsSection() {
  const [view, setView] = useState<ViewState>("loading");
  const [connections, setConnections] = useState<ConnectionEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [canConnect, setCanConnect] = useState(false);
  const [busy, setBusy] = useState<ConnectionApp | null>(null);
  const [confirming, setConfirming] = useState<ConnectionApp | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  /* Read the sign-in result once, then take it out of the address bar. */
  const [params, setParams] = useSearchParams();
  const [notice, setNotice] = useState(() => returnMessage(params));
  const noticeRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    if (!params.has("connect")) return;
    const rest = new URLSearchParams(params);
    rest.delete("connect");
    rest.delete("result");
    setParams(rest, { replace: true });
  }, [params, setParams]);

  useEffect(() => {
    /* Again once the list is in, since the page grows above and below. */
    noticeRef.current?.scrollIntoView({ block: "center" });
  }, [view]);

  /* Coming back with the browser's Back button can restore a busy page. */
  useEffect(() => {
    const reset = () => setBusy(null);
    window.addEventListener("pageshow", reset);
    return () => window.removeEventListener("pageshow", reset);
  }, []);

  const load = useCallback(async () => {
    setView("loading");
    setError(null);
    try {
      const data = await getConnections();
      setConnections(Array.isArray(data) ? data : []);
      setView("ready");
      setCanConnect(await canStartConnection());
    } catch (e) {
      if (e instanceof ApiError && e.kind === "http" && e.status === 404) {
        setView("hidden");
        return;
      }
      setError("Could not check your accounts right now.");
      setView("error");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function connect(app: ConnectionApp) {
    setBusy(app);
    setNotice(null);
    setActionError(null);
    try {
      const { authorizeUrl } = await startConnection(app);
      if (!isSafeAuthorizeUrl(authorizeUrl)) throw new Error("unsafe sign-in address");
      window.location.assign(authorizeUrl);
    } catch (e) {
      setBusy(null);
      if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
        setCanConnect(false);
        return;
      }
      setActionError(`Could not open the ${APP_LABEL[app]} sign-in. Please try again.`);
    }
  }

  async function disconnect(app: ConnectionApp) {
    setBusy(app);
    setNotice(null);
    setActionError(null);
    try {
      await removeConnection(app);
      setConfirming(null);
      await load();
    } catch {
      setActionError(`Could not disconnect ${APP_LABEL[app]}. Please try again.`);
    } finally {
      setBusy(null);
    }
  }

  if (view === "hidden") return null;

  return (
    <section aria-labelledby="accounts-h" className={styles.section}>
      <h2 id="accounts-h" className={styles.h2}>
        Your accounts
      </h2>
      <Surface padding="lg" className={styles.card}>
        {notice && (
          <p ref={noticeRef} role="status" className={styles.note}>
            <Icon name="info" size={16} />
            <span>{notice}</span>
          </p>
        )}
        {actionError && (
          <p role="alert" className={styles.problem}>
            <Icon name="info" size={16} />
            <span>{actionError}</span>
          </p>
        )}
        {view === "loading" && (
          <p className={styles.working}>
            <Spinner />
            Just a moment.
          </p>
        )}
        {view === "error" && (
          <>
            <p role="alert" className={styles.problem}>
              <Icon name="info" size={16} />
              <span>{error}</span>
            </p>
            <div className={styles.actions}>
              <Button type="button" variant="secondary" size="md" onClick={() => void load()}>
                Try again
              </Button>
            </div>
          </>
        )}
        {view === "ready" && connections.length === 0 && (
          <p className={styles.body}>No accounts to show yet.</p>
        )}
        {view === "ready" && connections.length > 0 && (
          <ul className={styles.results} role="list">
            {connections.map((conn) => {
              const meta = STATUS_META[conn.status] ?? STATUS_META.not_checked;
              const actions = canConnect ? actionsFor(conn) : [];
              const needsSetup =
                actions.length === 0 &&
                (conn.status === "not_connected" || conn.status === "reconnect");
              const name = APP_LABEL[conn.app] ?? conn.app;
              return (
                <li key={conn.app} className={styles.accountRow}>
                  <div className={styles.accountMain}>
                    <span className={styles.stepLabel}>{name}</span>
                    <StatusPill tone={meta.tone}>{meta.text}</StatusPill>
                  </div>
                  {conn.account && <p className={styles.reason}>{conn.account}</p>}
                  {needsSetup && <p className={styles.reason}>{NOT_CONNECTED_NOTE}</p>}
                  {confirming === conn.app ? (
                    <>
                      <p className={styles.confirmText}>
                        Disconnect {name}? TeachOnce will not be able to use it until you connect
                        it again.
                      </p>
                      <div className={styles.actions}>
                        <Button
                          type="button"
                          variant="primary"
                          size="md"
                          disabled={busy !== null}
                          onClick={() => void disconnect(conn.app)}
                        >
                          {busy === conn.app ? "Disconnecting…" : "Yes, disconnect"}
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          size="md"
                          disabled={busy !== null}
                          onClick={() => setConfirming(null)}
                        >
                          Cancel
                        </Button>
                      </div>
                    </>
                  ) : (
                    actions.length > 0 && (
                      <div className={styles.actions}>
                        {actions.map((action) => (
                          <Button
                            key={action}
                            type="button"
                            variant={action === "disconnect" ? "ghost" : "secondary"}
                            size="md"
                            disabled={busy !== null}
                            aria-label={
                              action === "signin"
                                ? `Sign in again to ${name}`
                                : `${action === "connect" ? "Connect" : "Disconnect"} ${name}`
                            }
                            onClick={() => {
                              if (action !== "disconnect") return void connect(conn.app);
                              setActionError(null);
                              setConfirming(conn.app);
                            }}
                          >
                            {action === "connect"
                              ? "Connect"
                              : action === "signin"
                                ? "Sign in again"
                                : "Disconnect"}
                          </Button>
                        ))}
                      </div>
                    )
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Surface>
    </section>
  );
}
