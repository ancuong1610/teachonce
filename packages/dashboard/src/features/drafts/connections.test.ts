import { afterEach, describe, expect, it, vi } from "vitest";

import {
  accountHint,
  accountView,
  actionsFor,
  isSafeAuthorizeUrl,
  returnMessage,
} from "./connections";
import { removeConnection, startConnection, type ConnectionEntry } from "./runsApi";

const answer = (status: number) =>
  vi.stubGlobal("fetch", vi.fn(async () => new Response(status === 204 ? null : "{}", { status })));

afterEach(() => vi.unstubAllGlobals());

const gmail = (over: Partial<ConnectionEntry>): ConnectionEntry => ({
  app: "gmail",
  status: "not_checked",
  ...over,
});

describe("account buttons", () => {
  it("follow the access state, and only that", () => {
    expect(actionsFor(gmail({ grantStatus: "not_connected" }))).toEqual(["connect"]);
    expect(actionsFor(gmail({ grantStatus: "reconnect" }))).toEqual(["signin", "disconnect"]);
    expect(actionsFor(gmail({ grantStatus: "granted" }))).toEqual(["disconnect"]);
    expect(actionsFor(gmail({ grantStatus: "unavailable" }))).toEqual([]);
    expect(actionsFor(gmail({ grantStatus: "unavailable", account: "a@example.com" }))).toEqual([
      "disconnect",
    ]);
    expect(actionsFor(gmail({}))).toEqual([]);
    expect(actionsFor(gmail({ app: "excel", grantStatus: "not_connected" }))).toEqual([]);
  });

  it("keeps access given apart from a run that worked", () => {
    const granted = accountView(gmail({ grantStatus: "granted" }));
    expect(granted.label).toBe("Access given");
    expect(granted.note).toMatch(/No run has worked/);
    expect(accountView(gmail({ grantStatus: "granted", status: "connected" })).note).toMatch(
      /earlier run worked/,
    );
    const manual = accountView(gmail({ grantStatus: "not_connected", status: "connected" }));
    expect(manual.label).toBe("Set up by hand");
    expect(manual.note).toMatch(/run has worked/);
    expect(accountView(gmail({ grantStatus: "unavailable" })).label).toBe("Set up, not tried yet");
  });

  it("suggests the same account for the other app", () => {
    const list = [
      gmail({ account: "a@example.com" }),
      gmail({ app: "sheets", grantStatus: "not_connected" }),
    ];
    expect(accountHint("sheets", list)).toBe("a@example.com");
    expect(accountHint("gmail", [gmail({})])).toBeUndefined();
  });

  it("sends the cookie and the suggestion", async () => {
    const fetched = vi.fn(async (_url: string, _init?: RequestInit) => new Response("{}"));
    vi.stubGlobal("fetch", fetched);
    await startConnection("sheets", "a@example.com");
    await startConnection("gmail");
    expect(fetched.mock.calls[0][1]).toMatchObject({
      credentials: "include",
      body: '{"accountHint":"a@example.com"}',
    });
    expect(fetched.mock.calls[1][1]?.body).toBeUndefined();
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
