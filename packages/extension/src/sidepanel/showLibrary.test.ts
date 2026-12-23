import { afterEach, describe, expect, it, vi } from "vitest";

import { DASHBOARD_URL } from "../config";
import { showLibrary } from "./showLibrary";

function stubChrome(urls: string[]) {
  const tabs = {
    query: vi.fn(async () => urls.map((url, i) => ({ id: i + 1, windowId: 9, url }))),
    create: vi.fn(async () => ({})),
    update: vi.fn(async () => ({})),
  };
  const windows = { update: vi.fn(async () => ({})) };
  vi.stubGlobal("chrome", { tabs, windows });
  return { tabs, windows };
}

describe("showLibrary", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("focuses the library tab that is already open", async () => {
    const { tabs, windows } = stubChrome(["https://a.test/", `${DASHBOARD_URL}/library`]);
    await showLibrary();
    expect(tabs.update).toHaveBeenCalledWith(2, { active: true });
    expect(windows.update).toHaveBeenCalledWith(9, { focused: true });
    expect(tabs.create).not.toHaveBeenCalled();
  });

  it("opens the plain library when there is no such tab", async () => {
    const { tabs } = stubChrome([]);
    await showLibrary();
    expect(tabs.create).toHaveBeenCalledWith({ url: `${DASHBOARD_URL}/library` });
  });

  it("uses the hand-off link when the upload could not open it", async () => {
    const { tabs } = stubChrome([`${DASHBOARD_URL}/library`]);
    await showLibrary("http://x.test/library?recording=r1");
    expect(tabs.create).toHaveBeenCalledWith({ url: "http://x.test/library?recording=r1" });
  });
});
