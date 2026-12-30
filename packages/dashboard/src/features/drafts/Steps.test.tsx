import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { DraftStep, TrialStep } from "./api";
import { Steps } from "./DraftScreen";

function listItems(html: string): string[] {
  return html.match(/<li\b[^>]*>[\s\S]*?<\/li>/g) ?? [];
}

describe("Steps origin label", () => {
  it("marks only origin 'added' and hides it for recorded, null, and missing", () => {
    const steps: DraftStep[] = [
      { id: "s1", label: "Search Gmail", effect: "read", app: "gmail", origin: "recorded" },
      { id: "s2", label: "Mark as handled", effect: "write", app: "gmail", origin: "added" },
      { id: "s3", label: "Add row", effect: "write", app: "sheets", origin: null },
      { id: "s4", label: "Start", effect: "read", app: null },
    ];
    const items = listItems(renderToStaticMarkup(<Steps steps={steps} />));
    expect(items).toHaveLength(4);
    expect(items[0]).not.toContain("Added by TeachOnce");
    expect(items[1]).toContain("Added by TeachOnce");
    expect(items[2]).not.toContain("Added by TeachOnce");
    expect(items[3]).not.toContain("Added by TeachOnce");
  });

  it("keeps the label on the right step when reordered or relabeled", () => {
    const steps: DraftStep[] = [
      { id: "s3", label: "Renamed row step", effect: "write", app: "sheets", origin: "recorded" },
      { id: "s2", label: "Custom added label", effect: "write", app: "gmail", origin: "added" },
      { id: "s1", label: "Renamed search", effect: "read", app: "gmail", origin: "recorded" },
    ];
    const items = listItems(renderToStaticMarkup(<Steps steps={steps} />));
    expect(items).toHaveLength(3);
    expect(items[0]).toContain("Renamed row step");
    expect(items[0]).not.toContain("Added by TeachOnce");
    expect(items[1]).toContain("Custom added label");
    expect(items[1]).toContain("Added by TeachOnce");
    expect(items[2]).toContain("Renamed search");
    expect(items[2]).not.toContain("Added by TeachOnce");
  });

  it("shows the label in the results view too", () => {
    const steps: DraftStep[] = [
      { id: "s1", label: "Search Gmail", effect: "read", app: "gmail", origin: "recorded" },
      { id: "s2", label: "Mark as handled", effect: "write", app: "gmail", origin: "added" },
    ];
    const results: TrialStep[] = [
      { id: "s1", status: "succeeded", summary: "Found 2 emails" },
      { id: "s2", status: "skipped", summary: "Not run in test" },
    ];
    const items = listItems(renderToStaticMarkup(<Steps steps={steps} results={results} />));
    expect(items).toHaveLength(2);
    expect(items[0]).toContain("Worked");
    expect(items[0]).not.toContain("Added by TeachOnce");
    expect(items[1]).toContain("Skipped");
    expect(items[1]).toContain("Added by TeachOnce");
  });
});
