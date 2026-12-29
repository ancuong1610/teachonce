import type { RunRecord } from "./runsApi";

const emails = (n: number) => `${n} ${n === 1 ? "email" : "emails"}`;

/* "Skipped" from the server includes held and not-done ones; say those apart. */
export function skippedCount({ counts, held, notDone }: RunRecord): number {
  if (!counts) return 0;
  return Math.max(0, counts.skipped - (held?.length ?? 0) - (notDone ?? 0));
}

/* What a run left unfinished, in plain words. */
export function runNotes({
  held = [],
  notDone = 0,
  summaryEmail,
  noNewInvoicesEmail,
}: RunRecord): string[] {
  const notes: string[] = [];
  if (held.length > 0) {
    notes.push(
      `${emails(held.length)} held back, because we could not tell if ${held.length === 1 ? "it was" : "they were"} added. ` +
        "TeachOnce will not try again. Check your sheet and add any missing one by hand.",
    );
    for (const { sender, subject } of held) {
      notes.push(`Held: “${subject || "no subject"}” from ${sender || "unknown sender"}`);
    }
  }
  if (notDone > 0) notes.push(`${emails(notDone)} not done. The next run tries again.`);
  if (summaryEmail === "not_sent") notes.push("The summary email may not have been sent.");
  if (noNewInvoicesEmail === "sent") notes.push("TeachOnce emailed you that there was nothing new.");
  if (noNewInvoicesEmail === "attempted") {
    notes.push("The email saying there was nothing new is not confirmed as sent.");
  }
  return notes;
}
