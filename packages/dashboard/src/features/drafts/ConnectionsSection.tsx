import { useCallback, useEffect, useState } from "react";

import { Icon } from "@teachonce/shared";

import { Button, StatusPill, Surface, type BadgeTone } from "@/components/ui";

import { ApiError } from "./api";
import { Spinner } from "./DraftPage";
import styles from "./Drafts.module.css";
import { getConnections, type ConnectionApp, type ConnectionEntry, type ConnectionStatus } from "./runsApi";

const APP_LABEL: Record<ConnectionApp, string> = {
  gmail: "Gmail",
  excel: "Excel",
  sheets: "Google Sheets",
};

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

  const load = useCallback(async () => {
    setView("loading");
    setError(null);
    try {
      const data = await getConnections();
      setConnections(Array.isArray(data) ? data : []);
      setView("ready");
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

  if (view === "hidden") return null;

  return (
    <section aria-labelledby="accounts-h" className={styles.section}>
      <h2 id="accounts-h" className={styles.h2}>
        Your accounts
      </h2>
      <Surface padding="lg" className={styles.card}>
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
              const needsSetup = conn.status === "not_connected" || conn.status === "reconnect";
              return (
                <li key={conn.app} className={styles.accountRow}>
                  <div className={styles.accountMain}>
                    <span className={styles.stepLabel}>{APP_LABEL[conn.app] ?? conn.app}</span>
                    <StatusPill tone={meta.tone}>{meta.text}</StatusPill>
                  </div>
                  {needsSetup && <p className={styles.reason}>{NOT_CONNECTED_NOTE}</p>}
                </li>
              );
            })}
          </ul>
        )}
      </Surface>
    </section>
  );
}
