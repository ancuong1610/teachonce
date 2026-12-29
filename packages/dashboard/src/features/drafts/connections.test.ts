import { afterEach, describe, expect, it, vi } from "vitest";

import {
  accountHint,
  accountNote,
  actionsFor,
  appMark,
  isSafeAuthorizeUrl,
  needsSignIn,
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
    expect(appMark(gmail({ grantStatus: "granted" }))).toBe("connected");
    expect(accountNote(gmail({ grantStatus: "granted" }))).toMatch(/No run has worked/);
    expect(accountNote(gmail({ grantStatus: "granted", status: "connected" }))).toMatch(
      /earlier run worked/,
    );
  });

  it("marks a row by what can be used", () => {
    expect(appMark(gmail({ grantStatus: "reconnect", status: "not_connected" }))).toBe("signin");
    expect(appMark(gmail({ grantStatus: "granted", status: "not_connected" }))).toBe("not_ready");
    expect(appMark(gmail({ grantStatus: "not_connected", status: "not_connected" }))).toBe(
      "not_connected",
    );
    expect(appMark(gmail({ grantStatus: "not_connected", status: "not_checked" }))).toBe(
      "not_connected",
    );
    const manual = gmail({ grantStatus: "not_connected", status: "connected" });
    expect(appMark(manual)).toBe("connected");
    expect(accountNote(manual)).toMatch(/set up by hand/);
  });

  it("finds used apps that need sign-in again", () => {
    const expiredGmail = gmail({ grantStatus: "reconnect", status: "not_connected" });
    const expiredSheets = gmail({ app: "sheets", grantStatus: "reconnect" });
    const grantedGmail = gmail({ grantStatus: "granted", status: "connected" });

    expect(needsSignIn([expiredGmail], ["gmail"])).toEqual(["gmail"]);
    expect(needsSignIn([expiredGmail, expiredSheets], ["gmail"])).toEqual(["gmail"]);
    expect(needsSignIn([expiredSheets], ["gmail"])).toEqual([]);
    expect(needsSignIn([grantedGmail], ["gmail"])).toEqual([]);
    expect(needsSignIn([], ["gmail"])).toEqual([]);
    expect(needsSignIn([expiredGmail], [])).toEqual([]);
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
