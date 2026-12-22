/**
 * Repairing steps after recording.
 *
 * A step is a stretch of time: it starts at `at` and owns everything recorded
 * until the next step starts. Editing steps only moves those start times, so
 * screenshots and actions can never end up in an order that did not happen.
 */
import type { CaptureMarker, PhaseMarker } from "@teachonce/shared";

/** The step owning a moment: the last one that has started by then. */
export function stepIndexAt(steps: PhaseMarker[], at: number): number {
  for (let i = steps.length - 1; i > 0; i--) if (steps[i].at <= at) return i;
  return 0;
}

export function assignSteps<T extends CaptureMarker>(captures: T[], steps: PhaseMarker[]): T[] {
  return captures.map((c) => ({ ...c, phaseId: steps[stepIndexAt(steps, c.at)].id }));
}

/**
 * Move a screenshot to another step. Moving later takes what was done since the
 * previous screenshot and everything after it in between; moving earlier takes
 * the screenshot and everything before it in between.
 */
export function moveCapture(
  steps: PhaseMarker[],
  captures: CaptureMarker[],
  captureId: string,
  target: number,
): PhaseMarker[] {
  const moved = captures.find((c) => c.id === captureId);
  if (!moved || target < 0 || target >= steps.length) return steps;
  const source = stepIndexAt(steps, moved.at);
  if (target === source) return steps;
  if (target > source) {
    const previous = Math.max(-1, ...captures.filter((c) => c.at < moved.at).map((c) => c.at));
    const start = Math.max(steps[source].at, previous + 1);
    return steps.map((s, i) => (i > source && i <= target ? { ...s, at: start } : s));
  }
  return steps.map((s, i) => (i > target && i <= source ? { ...s, at: moved.at + 1 } : s));
}

/** Add an empty step after `index`. It fills up when screenshots are moved into it. */
export function addStep(
  steps: PhaseMarker[],
  index: number,
  id: string,
  endedAt: number,
): PhaseMarker[] {
  const at = steps[index + 1]?.at ?? Math.max(endedAt, steps[steps.length - 1]?.at ?? 0);
  const next = [...steps];
  next.splice(index + 1, 0, { id, at, title: "New step" });
  return next;
}

/** Remove a step; what was done in it joins the step before (or after, for the first). */
export function removeStep(steps: PhaseMarker[], index: number): PhaseMarker[] {
  if (steps.length < 2 || !steps[index]) return steps;
  const next = steps.filter((_, i) => i !== index);
  if (index === 0) next[0] = { ...next[0], at: steps[0].at };
  return next;
}

/**
 * Custom events once the steps were edited: the original step-cut markers would
 * contradict the new start times, so they go, and screenshot markers are relabelled.
 */
export function eventsForSteps(events: unknown[], steps: PhaseMarker[]): unknown[] {
  return events.flatMap((ev) => {
    const e = ev as { timestamp?: unknown; data?: { tag?: unknown; payload?: object } };
    if (e?.data?.tag === "teachonce-phase-cut") return [];
    if (e?.data?.tag === "teachonce-capture" && typeof e.timestamp === "number") {
      const phaseId = steps[stepIndexAt(steps, e.timestamp)].id;
      return [{ ...e, data: { ...e.data, payload: { ...e.data.payload, phaseId } } }];
    }
    return [ev];
  });
}
