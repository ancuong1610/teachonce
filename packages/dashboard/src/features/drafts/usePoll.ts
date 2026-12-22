import { useEffect } from "react";

export const POLL_MS = 2000;

/**
 * Calls `callback` every `POLL_MS` while `active` is true and the page is
 * visible. Catches up immediately when the page becomes visible again.
 */
export function usePoll(active: boolean, callback: () => void, intervalMs = POLL_MS) {
  useEffect(() => {
    if (!active) return;
    const tick = () => {
      if (!document.hidden) callback();
    };
    const timer = window.setInterval(tick, intervalMs);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [active, callback, intervalMs]);
}
