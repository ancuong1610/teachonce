import { removedCapturesStorageKey } from "../config";

/**
 * Load persisted removed screenshot ids for a session from chrome.storage.local.
 */
export async function loadRemovedCaptureIds(sessionId: string): Promise<Set<string>> {
  const key = removedCapturesStorageKey(sessionId);
  const store = await chrome.storage.local.get(key);
  const raw = store[key];
  if (!Array.isArray(raw)) return new Set();
  return new Set(raw.filter((id): id is string => typeof id === "string" && id.length > 0));
}

/**
 * Persist removed screenshot ids for a session in chrome.storage.local.
 * If empty, removes the storage key.
 */
export async function saveRemovedCaptureIds(
  sessionId: string,
  ids: ReadonlySet<string>,
): Promise<void> {
  const key = removedCapturesStorageKey(sessionId);
  if (ids.size === 0) {
    await chrome.storage.local.remove(key);
    return;
  }
  await chrome.storage.local.set({ [key]: [...ids] });
}

/**
 * Remove `teachonce-capture` custom events whose payload.id is in `removedCaptureIds`.
 * All other custom events and kept captures are preserved unchanged.
 */
export function filterRemovedCaptureEvents<T>(
  customEvents: T[],
  removedCaptureIds: ReadonlySet<string>,
): T[] {
  if (removedCaptureIds.size === 0) return customEvents;
  return customEvents.filter((ev) => {
    if (!ev || typeof ev !== "object") return true;
    const data = (ev as { data?: { tag?: unknown; payload?: { id?: unknown } } }).data;
    if (data?.tag !== "teachonce-capture") return true;
    const id = data.payload?.id;
    return typeof id !== "string" || !removedCaptureIds.has(id);
  });
}
