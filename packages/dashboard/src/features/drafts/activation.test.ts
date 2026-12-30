import { afterEach, describe, expect, it, vi } from "vitest";

import { effectLines, needsTurnOn, refusalText } from "./activation";
import { activate, getActivation } from "./runsApi";

afterEach(() => vi.unstubAllGlobals());

describe("turning a workflow on", () => {
  it("has a next step for every refusal", () => {
    for (const code of [
      "activation_required",
      "activation_expired",
      "activation_drift",
      "connection_needed",
      "draft_outdated",
      "run_active",
    ]) {
      expect(refusalText(code, "gmail")).toBeTruthy();
    }
    expect(refusalText("connection_needed", "sheets")).toMatch(/Google Sheets/);
    expect(refusalText("something_else")).toBeNull();
    expect(needsTurnOn("activation_drift")).toBe(true);
    expect(needsTurnOn("run_active")).toBe(false);
  });

  it("says only what the workflow does", () => {
    const lines = effectLines({
      accounts: [],
      target: { sheetName: "Invoices", url: "", title: null },
      effects: ["read", "append"],
      recipient: null,
    });
    expect(lines).toHaveLength(2);
    expect(lines.join(" ")).not.toMatch(/summary/);
  });

  it("confirms with the token it was shown and keeps the app of a refusal", async () => {
    const fetched = vi.fn(async (_url: string, _init?: RequestInit) => new Response("{}"));
    vi.stubGlobal("fetch", fetched);
    await activate("d1", 2, "tok");
    expect(fetched.mock.calls[0][1]?.body).toBe('{"revision":2,"snapshotToken":"tok","confirmed":true}');
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response('{"detail":{"code":"connection_needed","app":"gmail"}}', { status: 409 }),
      ),
    );
    await expect(getActivation("d1", 2)).rejects.toMatchObject({ code: "connection_needed", app: "gmail" });
  });
});
