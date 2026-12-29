import type { ConnectionApp, ConnectionEntry } from "./runsApi";

export const APP_LABEL: Record<ConnectionApp, string> = {
  gmail: "Gmail",
  excel: "Excel",
  sheets: "Google Sheets",
};

export type ConnectionAction = "connect" | "signin" | "disconnect";

const isGoogle = (app: string) => app === "gmail" || app === "sheets";

/* Buttons only when the server says where access stands. Excel has no sign-in. */
export function actionsFor({ app, grantStatus, account }: ConnectionEntry): ConnectionAction[] {
  if (!isGoogle(app)) return [];
  if (grantStatus === "not_connected") return ["connect"];
  if (grantStatus === "reconnect") return ["signin", "disconnect"];
  if (grantStatus === "granted") return ["disconnect"];
  /* Sign-in switched off but an account is still saved: it can still be removed. */
  if (grantStatus === "unavailable" && account) return ["disconnect"];
  return [];
}

/* Which account to suggest at sign-in: this app's last one, else the other app's. */
export function accountHint(app: ConnectionApp, list: ConnectionEntry[]): string | undefined {
  const own = list.find((c) => c.app === app)?.account;
  return own ?? list.find((c) => c.app !== app && isGoogle(c.app))?.account;
}

/* The mark on an app's row. "connected" says access, never that a run worked. */
export type AppMark = "connected" | "signin" | "not_ready" | "not_connected";

export function appMark({ app, status, grantStatus }: ConnectionEntry): AppMark {
  if (isGoogle(app) && grantStatus === "reconnect") return "signin";
  if (isGoogle(app) && grantStatus === "granted") {
    return status === "not_connected" ? "not_ready" : "connected";
  }
  /* Sign-in is offered and not done: only a run that worked shows a setup by hand. */
  if (isGoogle(app) && grantStatus === "not_connected") {
    return status === "connected" ? "connected" : "not_connected";
  }
  /* No in-app sign-in: a manual setup still runs, so it must not look missing. */
  return status === "not_connected" ? "not_connected" : "connected";
}

/* Apps this workflow uses whose Google sign-in has ended. */
export function needsSignIn(list: ConnectionEntry[], used: string[]): ConnectionApp[] {
  return list.filter((c) => used.includes(c.app) && appMark(c) === "signin").map((c) => c.app);
}

/* The one line in an app's details, about what runs have shown. */
export function accountNote(conn: ConnectionEntry): string {
  const { app, status, grantStatus } = conn;
  const mark = appMark(conn);
  if (mark === "signin") return "TeachOnce's access has ended. Press Sign in again.";
  if (mark === "not_ready") {
    return "TeachOnce cannot use it yet. Ask the person who set up TeachOnce.";
  }
  if (mark === "not_connected") {
    return actionsFor(conn).includes("connect")
      ? "Press Connect to sign in."
      : "Ask the person who set up TeachOnce to connect this account.";
  }
  const byHand = isGoogle(app) && grantStatus === "not_connected";
  const worked = status === "connected" ? "An earlier run worked with it." : "No run has worked with it yet.";
  return byHand ? `${worked} It was set up by hand; connect to use your own sign-in instead.` : worked;
}

/* What to say after coming back from the sign-in page. A "connected" result
   claims nothing: only the server's account list describes the account. */
export function returnMessage(params: URLSearchParams): string | null {
  const app = params.get("connect");
  if (app !== "gmail" && app !== "sheets") return null;
  const result = params.get("result");
  if (result === "connected") return "You're back from sign-in.";
  if (result === "cancelled") {
    return `You cancelled signing in to ${APP_LABEL[app]}. Nothing was changed.`;
  }
  if (result === "failed") {
    return `Signing in to ${APP_LABEL[app]} did not work. Please try again.`;
  }
  return null;
}

export function isSafeAuthorizeUrl(url: unknown): url is string {
  if (typeof url !== "string") return false;
  try {
    return new URL(url).protocol === "https:";
  } catch {
    return false;
  }
}
