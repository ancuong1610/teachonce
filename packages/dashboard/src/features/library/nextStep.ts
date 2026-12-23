/* What a workflow is waiting for, in the words both the library and the review
   page use. Pure, so it can be tested without a browser. */
import type { DraftStatus } from "@/features/drafts/api";

export interface Progress {
  /** How many of Check, Try, Approve are behind the person. */
  done: number;
  /** The stage in front of them, or null when nothing is left. */
  current: number | null;
}

export interface NextStep {
  /** Status pill. */
  label: string;
  tone: "neutral" | "success" | "warning" | "stopped";
  /** One sentence: what happens now, or what to do. */
  sentence: string;
  /** Words on the button that opens the review page. */
  action: string;
  /** True when nothing moves until the person does something. */
  needsYou: boolean;
  /** Null when the three stages no longer apply. */
  progress: Progress | null;
}

export function nextStep(status: DraftStatus, trialStatus?: string | null): NextStep {
  switch (status) {
    case "drafting":
      return {
        label: "Being prepared",
        tone: "neutral",
        sentence: "TeachOnce is reading your recording. You don't need to do anything yet.",
        action: "Open",
        needsYou: false,
        progress: { done: 0, current: 0 },
      };
    case "needs_answers":
      return {
        label: "Needs your answers",
        tone: "warning",
        sentence: "Check the steps and answer a few questions.",
        action: "Check and answer",
        needsYou: true,
        progress: { done: 0, current: 0 },
      };
    case "ready":
      return {
        label: "Ready to try",
        tone: "neutral",
        sentence: "Try it. The test reads your real email and writes to your test file.",
        action: "Try it",
        needsYou: true,
        progress: { done: 1, current: 1 },
      };
    case "testing":
      return {
        label: "Trying it out",
        tone: "neutral",
        sentence: "TeachOnce is reading your real email and writing to your test file. This can take a moment.",
        action: "Open",
        needsYou: false,
        progress: { done: 1, current: 1 },
      };
    case "tested":
      return trialStatus === "succeeded"
        ? {
            label: "Waiting for your OK",
            tone: "success",
            sentence: "The test finished. Check the results before you approve.",
            action: "Review and approve",
            needsYou: true,
            progress: { done: 2, current: 2 },
          }
        : {
            label: "Needs attention",
            tone: "stopped",
            sentence: "The test did not work. See why, then try again.",
            action: "See what happened",
            needsYou: true,
            progress: { done: 1, current: 1 },
          };
    case "approved":
      return {
        label: "Ready to use",
        tone: "success",
        sentence: "Approved. Open it to run it or set a daily time.",
        action: "Open",
        needsYou: false,
        progress: { done: 3, current: null },
      };
    default:
      return {
        label: "Needs attention",
        tone: "stopped",
        sentence: "TeachOnce could not finish this one. See what happened.",
        action: "See what happened",
        needsYou: true,
        progress: null,
      };
  }
}
