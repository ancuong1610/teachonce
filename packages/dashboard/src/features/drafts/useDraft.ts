import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, getDraft, type Draft, type DraftStatusResponse } from "./api";

function isFullDraft(value: unknown): value is Draft {
  return (
    typeof value === "object" &&
    value !== null &&
    "draftId" in value &&
    "revision" in value &&
    "status" in value &&
    "steps" in value &&
    Array.isArray((value as Draft).steps)
  );
}

function isStatusResponse(value: unknown): value is DraftStatusResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as DraftStatusResponse).revision === "number" &&
    typeof (value as DraftStatusResponse).status === "string"
  );
}

export type DraftView =
  | { kind: "loading" }
  | { kind: "notfound" }
  | { kind: "unreachable" }
  | { kind: "ok"; draft: Draft };

export type ActionResult = "ok" | "busy" | "conflict" | "offline" | "rejected" | "failed";

const POLL_MS = 2000;

/**
 * Loads one draft and keeps it fresh while the back end is working on it
 * (drafting, testing). Polling stops for every other status and while the
 * page is hidden, and catches up the moment the page is visible again.
 */
export function useDraft(draftId: string) {
  const [view, setView] = useState<DraftView>({ kind: "loading" });
  const [lostContact, setLostContact] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const current = useRef(draftId);
  current.current = draftId;

  const load = useCallback(async () => {
    const id = draftId;
    try {
      const draft = await getDraft(id);
      if (current.current !== id) return;
      setLostContact(false);
      setView((prev) =>
        prev.kind === "ok" && prev.draft.revision > draft.revision ? prev : { kind: "ok", draft },
      );
    } catch (e) {
      if (current.current !== id) return;
      if (e instanceof ApiError && e.kind === "http" && e.status === 404) {
        setView({ kind: "notfound" });
        return;
      }
      setView((prev) => {
        if (prev.kind === "ok") {
          setLostContact(true);
          return prev;
        }
        return { kind: "unreachable" };
      });
    }
  }, [draftId]);

  useEffect(() => {
    setView({ kind: "loading" });
    setNotice(null);
    setLostContact(false);
    void load();
  }, [load]);

  const status = view.kind === "ok" ? view.draft.status : null;
  const working = status === "drafting" || status === "testing" || lostContact;
  useEffect(() => {
    if (!working) return;
    const tick = () => {
      if (!document.hidden) void load();
    };
    const timer = window.setInterval(tick, POLL_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [working, load]);

  /** Runs one button action. A second call while one is running does nothing. */
  const run = useCallback(
    async (
      action: () => Promise<unknown>,
      options?: { skipReload?: boolean; rejectedMessage?: string },
    ): Promise<ActionResult> => {
      if (busyRef.current) return "busy";
      const id = draftId;
      busyRef.current = true;
      setBusy(true);
      setNotice(null);
      try {
        const result = await action();
        if (current.current !== id) return "ok";
        if (options?.skipReload) return "ok";
        if (isFullDraft(result)) {
          setView((prev) =>
            prev.kind === "ok" && prev.draft.revision > result.revision ? prev : { kind: "ok", draft: result },
          );
        } else if (isStatusResponse(result)) {
          setView((prev) => {
            if (prev.kind !== "ok" || prev.draft.revision > result.revision) return prev;
            return {
              kind: "ok",
              draft: {
                ...prev.draft,
                revision: result.revision,
                status: result.status,
              },
            };
          });
        }
        await load();
        return "ok";
      } catch (e) {
        if (e instanceof ApiError && e.kind === "http" && e.status === 409) {
          await load();
          setNotice(
            "This workflow changed in the meantime, so we loaded the latest version. Please check it and try again.",
          );
          return "conflict";
        }
        if (e instanceof ApiError && e.kind === "network") {
          setNotice("TeachOnce isn't responding, so we can't tell if that worked. Check your connection and try again.");
          return "offline";
        }
        if (e instanceof ApiError && e.status === 422) {
          setNotice(
            options?.rejectedMessage ??
              "TeachOnce could not accept that. Please check your answers and try again.",
          );
          return "rejected";
        }
        setNotice("Something went wrong on our side. Nothing was changed. Please try again in a moment.");
        return "failed";
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    },
    [draftId, load],
  );

  return { view, lostContact, notice, busy, reload: load, run };
}
