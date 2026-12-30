import { describe, expect, it } from "vitest";

import { runNotes, skippedCount } from "./runNotes";
import type { RunRecord } from "./runsApi";

const run = (extra: Partial<RunRecord>) => ({ counts: null, ...extra }) as RunRecord;

describe("run notes", () => {
  it("says nothing for a clean run", () => {
    expect(runNotes(run({ held: [], notDone: 0, summaryEmail: "sent" }))).toEqual([]);
  });

  it("names held, not-done and a missing summary", () => {
    const notes = runNotes(run({ held: [{ sender: "a", subject: "b" }], notDone: 2, summaryEmail: "not_sent" }));
    expect(notes).toHaveLength(4);
    expect(notes[0]).toContain("1 email held back");
    expect(notes[1]).toContain("“b” from a");
    expect(notes[2]).toContain("2 emails not done");
  });

  it("does not count held or not-done emails as skipped", () => {
    const counts = { found: 5, written: 1, skipped: 4 };
    expect(skippedCount(run({ counts, held: [{ sender: "a", subject: "b" }], notDone: 2 }))).toBe(1);
  });

  it("reports the no-new-invoices email status", () => {
    expect(runNotes(run({ noNewInvoicesEmail: "sent" }))).toEqual([
      "TeachOnce emailed you that there was nothing new.",
    ]);
    expect(runNotes(run({ noNewInvoicesEmail: "attempted" }))).toEqual([
      "The email saying there was nothing new is not confirmed as sent.",
    ]);
  });
});
