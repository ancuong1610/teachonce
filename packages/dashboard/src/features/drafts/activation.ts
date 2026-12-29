import { APP_LABEL } from "./connections";
import type { ActivationSummary, ConnectionApp } from "./runsApi";

/* A refusal the owner fixes on the turn-on card, not on the button they pressed. */
export const needsTurnOn = (code: string | null) =>
  code === "activation_required" ||
  code === "activation_expired" ||
  code === "activation_drift" ||
  code === "connection_needed";

/* What happened and what to do next. Nothing was run in any of these. */
export function refusalText(code: string | null, app?: string | null): string | null {
  switch (code) {
    case "activation_required":
      return "Nothing was run. Check the details below and turn it on first.";
    case "activation_expired":
      return "These details were old. Check them again and turn it on.";
    case "activation_drift":
      return "Your account or sheet changed since you turned this on. Check them and turn it on again.";
    case "connection_needed": {
      const name = APP_LABEL[app as ConnectionApp] ?? "An account";
      return `${name} is not connected. Connect it in Apps, then turn this on again.`;
    }
    case "draft_outdated":
      return "This workflow was made with an older version, so it cannot run. Record the task again.";
    case "run_active":
      return "A run is already going, or the last one needs your check. Reload this page to see it.";
    default:
      return null;
  }
}

export function byHandMessage(app: string | null | undefined): string {
  const name = APP_LABEL[app as ConnectionApp] ?? "An account";
  return `Nothing was run. ${name} was set up by hand, and a run needs you to sign in with Google here. Open Apps, connect ${name}, then turn this on again. If there is no Connect button, ask the person who set up TeachOnce.`;
}

export function isAccountNamed(
  summary: ActivationSummary["summary"] | null | undefined,
  app: string | null | undefined,
): boolean {
  if (!summary || !app) return false;
  return Boolean(summary.accounts.find((a) => a.app === app)?.account);
}

export function refusalMessage(
  code: string | null,
  app?: string | null,
  summary?: ActivationSummary["summary"] | null,
): string | null {
  if (code === "connection_needed" && app && summary) {
    const entry = summary.accounts.find((a) => a.app === app);
    if (entry && entry.account === null) return byHandMessage(app);
  }
  return refusalText(code, app);
}

export function effectLines({ effects, recipient }: ActivationSummary["summary"]): string[] {
  const lines = {
    read: "Look for invoice emails in your Gmail.",
    append: "Add a row to your Google Sheet for each new one.",
    label: "Mark those emails as handled.",
    send: `Email a summary to ${recipient ?? "you"}.`,
  };
  return effects.map((effect) => lines[effect]).filter(Boolean);
}
