import type { ConnectionApp, ConnectionEntry } from "./runsApi";

export const APP_LABEL: Record<ConnectionApp, string> = {
  gmail: "Gmail",
  excel: "Excel",
  sheets: "Google Sheets",
};

export type ConnectionAction = "connect" | "signin" | "disconnect";

/* Excel has no sign-in here, so it gets no buttons. */
export function actionsFor({ app, status }: ConnectionEntry): ConnectionAction[] {
  if (app !== "gmail" && app !== "sheets") return [];
  if (status === "not_connected") return ["connect"];
  if (status === "reconnect") return ["signin", "disconnect"];
  return ["disconnect"];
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
