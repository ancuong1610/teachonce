import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { useSearchParams } from "react-router-dom";

import { Icon } from "@teachonce/shared";

import { Button } from "@/components/ui";

import { ApiError } from "./api";
import {
  accountHint,
  accountNote,
  actionsFor,
  appMark,
  APP_LABEL,
  isSafeAuthorizeUrl,
  returnMessage,
} from "./connections";
import { Spinner } from "./DraftPage";
import styles from "./AppsPanel.module.css";
import {
  getConnections,
  removeConnection,
  startConnection,
  type ConnectionApp,
  type ConnectionEntry,
} from "./runsApi";

type ViewState = "loading" | "ready" | "error";

const APP_TEXT: Record<ConnectionApp, { short: string; uses: string }> = {
  gmail: { short: "Find and label emails", uses: "Find invoice emails and label the ones it has handled." },
  sheets: { short: "Add rows to a spreadsheet", uses: "Add a row to your spreadsheet for each invoice." },
  excel: { short: "Add rows to a spreadsheet", uses: "Add a row to your spreadsheet for each invoice." },
};

/* The "Apps" button and its panel: one place to see and change what is connected. */
export function AppsPanel() {
  const [view, setView] = useState<ViewState>("loading");
  const [connections, setConnections] = useState<ConnectionEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<ConnectionApp | null>(null);
  const [confirming, setConfirming] = useState<ConnectionApp | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  /* Read the sign-in result once, then take it out of the address bar. */
  const [params, setParams] = useSearchParams();
  const [notice, setNotice] = useState(() => returnMessage(params));
  const dialogRef = useRef<HTMLDialogElement>(null);
  /* Coming back from sign-in opens the panel on what just happened. */
  const [open, setOpen] = useState(() => notice !== null);
  const [picked, setPicked] = useState<ConnectionApp | null>(null);

  useEffect(() => {
    if (!params.has("connect")) return;
    const rest = new URLSearchParams(params);
    rest.delete("connect");
    rest.delete("result");
    setParams(rest, { replace: true });
  }, [params, setParams]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (open && !dialog?.open) dialog?.showModal();
    if (!open && dialog?.open) dialog.close();
  }, [open]);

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
    } catch (e) {
      if (e instanceof ApiError && e.kind === "http" && e.status === 404) {
        setConnections([]);
        setView("ready");
        return;
      }
      setError("Could not check your accounts right now.");
      setView("error");
    }
  }, []);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  /* A view change can remove the focused button: keep focus inside the panel. */
  useEffect(() => {
    const dialog = dialogRef.current;
    if (open && !dialog?.contains(document.activeElement)) dialog?.focus();
  }, [open, view, picked, confirming, busy]);

  useEffect(() => {
    const openIt = (event: Event) => {
      const detail = (event as CustomEvent<unknown>).detail;
      const app: ConnectionApp | null = detail === "gmail" || detail === "sheets" ? detail : null;
      setNotice(null);
      setPicked(app);
      setConfirming(null);
      setActionError(null);
      setOpen(true);
    };
    window.addEventListener("teachonce:open-apps", openIt);
    return () => window.removeEventListener("teachonce:open-apps", openIt);
  }, []);

  function show(app: ConnectionApp | null) {
    setPicked(app);
    setConfirming(null);
    setActionError(null);
  }

  async function connect(app: ConnectionApp) {
    setBusy(app);
    setNotice(null);
    setActionError(null);
    try {
      const { authorizeUrl } = await startConnection(app, accountHint(app, connections));
      /* Closed while waiting: the person changed their mind, so stay here. */
      if (!dialogRef.current?.open) return setBusy(null);
      if (!isSafeAuthorizeUrl(authorizeUrl)) throw new Error("unsafe sign-in address");
      window.location.assign(authorizeUrl);
    } catch {
      setBusy(null);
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
      setNotice(`${APP_LABEL[app]} disconnected.`);
    } catch {
      setActionError(`Could not disconnect ${APP_LABEL[app]}. Please try again.`);
      /* It may have gone through anyway: ask the server what is true now. */
      setConfirming(null);
      await load();
    } finally {
      setBusy(null);
    }
  }

  const isComing = (c: ConnectionEntry) => c.app === "excel" && appMark(c) === "not_connected";
  const listed = connections.filter((c) => !isComing(c));
  const connected = listed.filter((c) => appMark(c) !== "not_connected");
  const available = listed.filter((c) => appMark(c) === "not_connected");
  const showExcelLater = !listed.some((c) => c.app === "excel");
  const current = connections.find((c) => c.app === picked);

  const mark = (conn: ConnectionEntry) => {
    const kind = appMark(conn);
    if (kind === "connected") return <span className={styles.ok}>✓ Connected</span>;
    if (kind === "signin") return <span className={styles.warn}>Sign in again</span>;
    if (kind === "not_ready") return <span className={styles.warn}>Not ready</span>;
    return actionsFor(conn).includes("connect") ? null : (
      <span className={styles.muted}>Not set up</span>
    );
  };

  const icon = (app: ConnectionApp) => (
    <span className={styles.icon} aria-hidden="true">
      {app === "gmail" ? "M" : app === "sheets" ? "S" : "X"}
    </span>
  );

  const group = (title: string, list: ConnectionEntry[]) =>
    list.length > 0 && (
      <>
        <h3 className={styles.label}>{title}</h3>
        <ul className={styles.card} role="list">
          {list.map((conn) => (
            <li key={conn.app} className={styles.item}>
              <button type="button" className={styles.open} onClick={() => show(conn.app)}>
                {icon(conn.app)}
                <span className={styles.name}>
                  <b>{APP_LABEL[conn.app]}</b>
                  <span className={styles.muted}>{APP_TEXT[conn.app].short}</span>
                </span>
                {mark(conn)}
              </button>
              {appMark(conn) === "not_connected" && actionsFor(conn).includes("connect") && (
                <Button
                  type="button"
                  variant="primary"
                  size="md"
                  disabled={busy !== null}
                  aria-label={`Connect ${APP_LABEL[conn.app]}`}
                  onClick={() => {
                    show(conn.app);
                    void connect(conn.app);
                  }}
                >
                  Connect
                </Button>
              )}
            </li>
          ))}
        </ul>
      </>
    );

  const detail = (conn: ConnectionEntry) => {
    const name = APP_LABEL[conn.app];
    const actions = actionsFor(conn);
    const hint = actions.includes("connect") ? accountHint(conn.app, connections) : null;
    return (
      <div className={`${styles.card} ${styles.detail}`}>
        <div className={styles.row}>
          {icon(conn.app)}
          <span className={styles.name}>
            <b>{name}</b>
            {conn.account && <span className={styles.muted}>{conn.account}</span>}
          </span>
          {mark(conn)}
        </div>
        <h3 className={styles.label}>TeachOnce uses it to</h3>
        <p>{APP_TEXT[conn.app].uses}</p>
        <p className={styles.muted}>{accountNote(conn)}</p>
        {hint && (
          <p className={styles.muted}>Google will suggest {hint}. You can pick another account.</p>
        )}
        {actions.includes("disconnect") && (
          <p className={styles.muted}>
            Disconnecting stops TeachOnce from using it for {name} only, so scheduled workflows that
            need it may stop working. Your Google account still lists TeachOnce until you remove it
            there.
          </p>
        )}
        {confirming === conn.app ? (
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
        ) : (
          <div className={styles.actions}>
            {actions.map((action) => (
              <Button
                key={action}
                type="button"
                variant={action === "disconnect" ? "secondary" : "primary"}
                size="md"
                disabled={busy !== null}
                onClick={() => {
                  if (action !== "disconnect") return void connect(conn.app);
                  setActionError(null);
                  setConfirming(conn.app);
                }}
              >
                {busy === conn.app && action !== "disconnect"
                  ? "Opening…"
                  : action === "connect"
                  ? "Connect"
                  : action === "signin"
                    ? "Sign in again"
                    : "Disconnect"}
              </Button>
            ))}
          </div>
        )}
      </div>
    );
  };

  return (
    <>
      <Button
        type="button"
        variant="secondary"
        onClick={() => {
          setNotice(null);
          show(null);
          setOpen(true);
        }}
      >
        Apps
      </Button>
      {/* On the body: the library column is hidden on narrow screens, the panel must not be. */}
      {createPortal(
      <dialog
        ref={dialogRef}
        tabIndex={-1}
        className={styles.panel}
        aria-labelledby="apps-h"
        onClose={() => {
          setOpen(false);
          window.dispatchEvent(new Event("teachonce:apps-changed"));
        }}
      >
        <div className={styles.head}>
          {current ? (
            <button type="button" className={styles.back} onClick={() => show(null)}>
              <Icon name="chevron-left" size={16} /> Apps
            </button>
          ) : null}
          <h2 id="apps-h" className={current ? styles.srOnly : styles.title}>
            Apps
          </h2>
          <Button type="button" variant="ghost" size="md" onClick={() => setOpen(false)}>
            Close
          </Button>
        </div>
        {notice && (
          <p role="status" className={styles.note}>
            {notice}
          </p>
        )}
        {actionError && (
          <p role="alert" className={styles.problem}>
            {actionError}
          </p>
        )}
        {view === "loading" && (
          <p className={styles.muted}>
            <Spinner /> Just a moment.
          </p>
        )}
        {view === "error" && (
          <>
            <p role="alert" className={styles.problem}>
              {error}
            </p>
            <Button type="button" variant="secondary" size="md" onClick={() => void load()}>
              Try again
            </Button>
          </>
        )}
        {view === "ready" &&
          (current ? (
            detail(current)
          ) : (
            <>
              {group("Connected", connected)}
              {group("Available", available)}
              {showExcelLater && (
                <>
                  <h3 className={styles.label}>Coming later</h3>
                  <ul className={styles.card} role="list">
                    <li className={`${styles.item} ${styles.later}`}>
                      <span className={styles.row}>
                        {icon("excel")}
                        <span className={styles.name}>
                          <b>Excel</b>
                        </span>
                        <span className={styles.muted}>Not available yet</span>
                      </span>
                    </li>
                  </ul>
                </>
              )}
            </>
          ))}
      </dialog>,
        document.body,
      )}
    </>
  );
}
