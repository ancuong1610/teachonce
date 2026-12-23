import { afterEach, describe, expect, it, vi } from "vitest";

import { actionsFor, isSafeAuthorizeUrl, returnMessage } from "./connections";
import { canStartConnection, removeConnection } from "./runsApi";

const answer = (status: number) =>
  vi.stubGlobal("fetch", vi.fn(async () => new Response(status === 204 ? null : "{}", { status })));

afterEach(() => vi.unstubAllGlobals());

describe("account buttons", () => {
  it("match the status, and Excel gets none", () => {
    expect(actionsFor({ app: "gmail", status: "not_connected" })).toEqual(["connect"]);
    expect(actionsFor({ app: "sheets", status: "reconnect" })).toEqual(["signin", "disconnect"]);
    expect(actionsFor({ app: "gmail", status: "connected" })).toEqual(["disconnect"]);
    expect(actionsFor({ app: "excel", status: "not_connected" })).toEqual([]);
  });

  it("appear only when the server has the sign-in address", async () => {
    answer(405);
    expect(await canStartConnection()).toBe(true);
    answer(404);
    expect(await canStartConnection()).toBe(false);
  });

  it("treats an empty 204 as a successful disconnect", async () => {
    answer(204);
    await expect(removeConnection("gmail")).resolves.toBeUndefined();
  });
});

describe("coming back from sign-in", () => {
  const read = (query: string) => returnMessage(new URLSearchParams(query));

  it("explains cancelled and failed, and never claims connected", () => {
    expect(read("connect=gmail&result=cancelled")).toMatch(/cancelled/);
    expect(read("connect=sheets&result=failed")).toMatch(/Google Sheets did not work/);
    expect(read("connect=gmail&result=connected")).toBe("You're back from sign-in.");
    expect(read("connect=excel&result=failed")).toBeNull();
  });

  it("follows only https sign-in pages", () => {
    expect(isSafeAuthorizeUrl("https://accounts.google.com/o/oauth2/auth")).toBe(true);
    for (const bad of ["http://example.com", "javascript:alert(1)", "/library", undefined]) {
      expect(isSafeAuthorizeUrl(bad)).toBe(false);
    }
  });
});
