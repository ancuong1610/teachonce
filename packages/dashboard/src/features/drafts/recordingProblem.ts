/* Why a recording could not become a draft, in plain words. */
import { ApiError } from "./api";

export type Problem = "missing" | "notfound" | "forbidden" | "unreachable" | "failed";

export const COPY: Record<Problem, { title: string; body: string; retry: boolean }> = {
  missing: {
    title: "No recording selected",
    body: "Open a workflow from the TeachOnce recorder after you send it, or go back to your library.",
    retry: false,
  },
  notfound: {
    title: "We can't find that recording",
    body: "It may have been removed, or the link is incomplete. Record the workflow again to continue.",
    retry: false,
  },
  forbidden: {
    title: "This recording isn't approved for TeachOnce to use",
    body: "When you review a recording before sending it, allow TeachOnce to use it. Then send it again.",
    retry: false,
  },
  unreachable: {
    title: "TeachOnce isn't responding",
    body: "Your recording is safe. Check that TeachOnce is running and your connection works, then try again.",
    retry: true,
  },
  failed: {
    title: "We couldn't start your workflow",
    body: "Something went wrong on our side. Nothing was changed. Please try again.",
    retry: true,
  },
};

export function classify(e: unknown): Problem {
  if (e instanceof ApiError) {
    if (e.kind === "network") return "unreachable";
    if (e.status === 404 || e.status === 422) return "notfound";
    if (e.status === 403) return "forbidden";
  }
  return "failed";
}
