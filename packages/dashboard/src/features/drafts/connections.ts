import type { ConnectionApp, ConnectionEntry, ConnectionStatus } from "./runsApi";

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

export interface AccountView {
  tone: "neutral" | "stopped" | "warning";
  label: string;
  /** What runs have shown, kept apart from whether access was given. */
  note: string;
}

const RUN_VIEW: Record<ConnectionStatus, AccountView> = {
  connected: {
    tone: "neutral",
    label: "Worked in an earlier run",
    note: "Nothing to do. Your next run will show if it still works.",
  },
  not_checked: {
    tone: "neutral",
    label: "Set up, not tried yet",
    note: "Try one of your workflows to check it.",
  },
  not_connected: {
    tone: "stopped",
    label: "Not set up",
    note: "Ask the person who set up TeachOnce to connect this account.",
  },
  reconnect: {
    tone: "warning",
    label: "Sign in again",
    note: "Ask the person who set up TeachOnce to connect this account.",
  },
};

export function accountView({ app, status, grantStatus }: ConnectionEntry): AccountView {
  if (!isGoogle(app) || !grantStatus || grantStatus === "unavailable") {
    return RUN_VIEW[status] ?? RUN_VIEW.not_checked;
  }
  if (grantStatus === "reconnect") {
    return { tone: "warning", label: "Sign in again", note: "TeachOnce's access has ended. Press Sign in again." };
  }
  if (grantStatus === "not_connected") {
    if (status === "not_connected") {
      return { tone: "stopped", label: "Not connected", note: "Press Connect to sign in." };
    }
    /* A manual setup still runs, so it must not look missing. */
    const worked = status === "connected" ? "A run has worked with it. " : "";
    return {
      tone: "neutral",
      label: "Set up by hand",
      note: `${worked}Connect to use your own sign-in instead.`,
    };
  }
  const note =
    status === "connected"
      ? "An earlier run worked with this account."
      : status === "not_connected"
        ? "TeachOnce cannot use it yet. Ask the person who set up TeachOnce."
        : "No run has worked with it yet. Try one of your workflows.";
  return { tone: "neutral", label: "Access given", note };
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
