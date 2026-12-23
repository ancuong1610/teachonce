import { DASHBOARD_URL } from "../config";

/**
 * Bring the workflow library to the front, reusing a tab if there is one.
 * `unopened` is the hand-off link of an upload whose tab never opened; it is
 * the only case where that link is used again, as it makes the draft.
 */
export async function showLibrary(unopened?: string): Promise<void> {
  const origin = DASHBOARD_URL.replace(/\/+$/, "");
  if (unopened) {
    await chrome.tabs.create({ url: unopened });
    return;
  }
  const tabs = await chrome.tabs.query({});
  const find = (path: string) => tabs.find((t) => t.url?.startsWith(`${origin}${path}`));
  const tab = find("/library") ?? find("/drafts/");
  if (tab?.id === undefined) {
    await chrome.tabs.create({ url: `${origin}/library` });
    return;
  }
  await chrome.tabs.update(tab.id, { active: true });
  await chrome.windows.update(tab.windowId, { focused: true });
}
